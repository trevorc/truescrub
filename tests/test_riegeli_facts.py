"""Pins the riegeli behaviour that shalshelet's design depends on.

`shalshelet.md` section 10 lists five facts about riegeli's Python bindings.
Sections 5, 6 and 7 are built on them: the rotation policy assumes
estimated_size() under-reports, segment metadata is written once at creation
because appends cannot write it, and the tolerant tail reader assumes a
truncated file surfaces through the recovery callback at close() rather than
during iteration.

A riegeli bump that changes any of them must fail a named test here rather
than silently invalidating the format. These tests therefore assert riegeli's
behaviour directly and use no shalshelet code.

GameStateEntry stands in for an arbitrary record type; MESSAGE_TYPE and
make_entry are the only places that know which message it is.
"""
import pathlib
import random

import pytest

import riegeli
from truescrub.proto.game_state_pb2 import GameState, GameStateEntry

MESSAGE_TYPE = GameStateEntry
OTHER_MESSAGE_TYPE = GameState

BLOCK_SIZE = 64 * 1024


def make_entry(record_id: int, padding: int = 0) -> GameStateEntry:
  """An entry carrying `padding` characters of poorly compressible payload.

  The payload is seeded per record so runs are reproducible. It has to
  resist compression: shalshelet writes with 'transpose', and repetitive
  padding compresses so far that a megabyte of records lands in a single
  64 KiB block, which would quietly defeat any test about block boundaries.
  """
  entry = GameStateEntry(game_state_id=record_id)
  entry.created_at.FromSeconds(1_700_000_000 + record_id)
  if padding:
    entry.game_state.map.name = random.Random(record_id).randbytes(
      (padding + 1) // 2).hex()[:padding]
  return entry


def write_log(path: pathlib.Path, entries, *, metadata=None,
              options: str = 'transpose', flush_every: int = 0) -> None:
  with open(path, 'wb') as fp:
    writer = riegeli.RecordWriter(
      fp, owns_dest=False, options=options, metadata=metadata)
    try:
      for i, entry in enumerate(entries, start=1):
        writer.write_message(entry)
        if flush_every and i % flush_every == 0:
          writer.flush()
    finally:
      writer.close()


def read_all(path: pathlib.Path, *, recovery=None) -> list:
  """Reads every record, closing the reader inside the call.

  close() is inside so that a truncation reported only at close still
  reaches `recovery` before this returns.
  """
  with open(path, 'rb') as fp:
    reader = riegeli.RecordReader(fp, owns_src=False, recovery=recovery)
    try:
      reader.check_file_format()
      return list(reader.read_messages(message_type=MESSAGE_TYPE))
    finally:
      reader.close()


def read_metadata(path: pathlib.Path) -> riegeli.RecordsMetadata:
  with open(path, 'rb') as fp:
    reader = riegeli.RecordReader(fp, owns_src=False)
    try:
      reader.check_file_format()
      return reader.read_metadata()
    finally:
      reader.close()


def metadata_for(message_type) -> riegeli.RecordsMetadata:
  metadata = riegeli.RecordsMetadata()
  riegeli.set_record_type(metadata, message_type)
  return metadata


class TestRecoveryCallback:
  """Fact 1: invalid regions raise, or are skipped and reported."""

  def test_invalid_contents_raise_without_recovery(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    corrupt_byte(path, path.stat().st_size // 2)

    with pytest.raises(riegeli.RiegeliError):
      read_all(path)

  def test_strict_reading_yields_the_prefix_before_raising(self, tmp_path):
    """A strict read is not all-or-nothing; it streams, then fails.

    Section 6 reads sealed segments strictly. This decides what a consumer
    of that path can observe: records already yielded stay yielded, so a
    caller that accumulates as it iterates ends up holding a partial
    segment alongside the exception, and shalshelet's reader must not
    present that partial result as a complete one.
    """
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    corrupt_byte(path, path.stat().st_size // 2)

    seen = []
    with pytest.raises(riegeli.RiegeliError):
      with open(path, 'rb') as fp:
        reader = riegeli.RecordReader(fp, owns_src=False)
        try:
          reader.check_file_format()
          for record in reader.read_messages(message_type=MESSAGE_TYPE):
            seen.append(record.game_state_id)
        finally:
          reader.close()

    assert seen == list(range(1, len(seen) + 1))
    assert 0 < len(seen) < 50

  def test_the_skipped_region_brackets_the_damage(self, tmp_path):
    """The reported byte range must actually contain the corrupted byte.

    Asserting only that begin < end would hold for any two numbers. Salvage
    reports these bounds to a human as the extent of what was lost, so what
    matters is that they bracket the real damage and stay near it.
    """
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    offset = path.stat().st_size // 2
    corrupt_byte(path, offset)

    skipped = []
    read_all(path, recovery=skipped.append)

    assert len(skipped) == 1
    region = skipped[0]
    assert isinstance(region, riegeli.SkippedRegion)
    assert region.begin <= offset < region.end
    assert region.length == region.end - region.begin
    assert region.end <= path.stat().st_size
    assert region.message

  def test_stop_iteration_truncates_the_recovered_set(self, tmp_path):
    """Stopping must lose the suffix a continuing callback would recover.

    Comparing the two runs of the same file is what makes this falsifiable:
    if StopIteration were ignored, both sets would be identical.
    """
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    corrupt_byte(path, path.stat().st_size // 2)

    def stop(region):
      raise StopIteration

    continued = [r.game_state_id for r in read_all(path, recovery=lambda _: None)]
    stopped = [r.game_state_id for r in read_all(path, recovery=stop)]

    assert stopped, 'expected the prefix before the damage'
    assert set(stopped) < set(continued), 'StopIteration recovered as much'
    assert max(continued) > max(stopped), 'the suffix was not resumed'


class TestTruncationIsReportedAtClose:
  """Fact 1, the half section 6 depends on.

  A truncated file looks like a clean end of data while iterating. Only
  close() reports it. A tolerant tail reader that runs its recovery logic
  during iteration alone cannot tell a torn tail from the end of the log.
  """

  def test_iteration_over_a_truncated_file_does_not_report(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    truncate_mid_chunk(path)

    skipped = []
    with open(path, 'rb') as fp:
      reader = riegeli.RecordReader(fp, owns_src=False,
                                    recovery=skipped.append)
      try:
        reader.check_file_format()
        records = list(reader.read_messages(message_type=MESSAGE_TYPE))
        during_iteration = list(skipped)
      finally:
        reader.close()

    assert records, 'expected the undamaged prefix to be readable'
    assert during_iteration == []
    assert len(skipped) == 1
    assert skipped[0].end == path.stat().st_size

  def test_truncation_raises_at_close_without_recovery(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    truncate_mid_chunk(path)

    with pytest.raises(riegeli.RiegeliError):
      read_all(path)


class TestMetadata:
  """Fact 2: metadata is written only when writing from the beginning."""

  def test_metadata_round_trips_when_written_from_the_beginning(self,
                                                                tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(1)], metadata=metadata_for(MESSAGE_TYPE))
    metadata = read_metadata(path)

    assert (metadata.record_type_name ==
            MESSAGE_TYPE.DESCRIPTOR.full_name)

  def test_recovered_record_type_is_not_the_generated_class(self, tmp_path):
    """get_record_type() rebuilds the class from the embedded descriptor.

    It resolves record_type_name against the file_descriptor carried in the
    metadata, not against the generated module, so the result is a distinct
    class that merely shares a full name. Type agreement must therefore be
    checked on DESCRIPTOR.full_name; `is` and `==` on the class both fail.
    """
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(1)], metadata=metadata_for(MESSAGE_TYPE))
    recovered = riegeli.get_record_type(read_metadata(path))

    assert recovered is not MESSAGE_TYPE
    assert recovered.DESCRIPTOR.full_name == MESSAGE_TYPE.DESCRIPTOR.full_name

  def test_metadata_is_ignored_when_appending(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(1)], metadata=metadata_for(MESSAGE_TYPE))

    with open(path, 'ab') as fp:
      writer = riegeli.RecordWriter(
        fp, owns_dest=False, options='transpose',
        metadata=metadata_for(OTHER_MESSAGE_TYPE))
      try:
        writer.write_message(make_entry(2))
      finally:
        writer.close()

    with open(path, 'rb') as fp:
      reader = riegeli.RecordReader(fp, owns_src=False)
      try:
        reader.check_file_format()
        metadata = reader.read_metadata()
        records = list(reader.read_messages(message_type=MESSAGE_TYPE))
      finally:
        reader.close()

    assert metadata.record_type_name == MESSAGE_TYPE.DESCRIPTOR.full_name
    assert [r.game_state_id for r in records] == [1, 2]


class TestEstimatedSize:
  """Fact 3: estimated_size() under-reports, so rotation is a soft limit."""

  def test_estimated_size_excludes_the_open_chunk(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    with open(path, 'wb') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        for i in range(1, 201):
          writer.write_message(make_entry(i, padding=256))
        buffered = writer.estimated_size()
      finally:
        writer.close()

    assert buffered < path.stat().st_size

  def test_estimated_size_is_exact_after_flushing_from_object(self, tmp_path):
    """Closing the open chunk removes the under-estimation.

    Section 10 records only that estimated_size() under-reports, which makes
    rotation a soft limit. It is exact once flush(FROM_OBJECT) has closed the
    chunk, so a rotation decision that must be precise can buy precision for
    the price of a chunk boundary.
    """
    path = tmp_path / 'log.riegeli'
    with open(path, 'wb') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        for i in range(1, 201):
          writer.write_message(make_entry(i, padding=256))
        writer.flush(riegeli.FlushType.FROM_OBJECT)
        flushed = writer.estimated_size()
      finally:
        writer.close()

    assert flushed == path.stat().st_size

  def test_estimated_size_seeds_from_the_destination_when_appending(
      self, tmp_path):
    path = tmp_path / 'log.riegeli'
    write_log(path, [make_entry(i, padding=256) for i in range(1, 51)],
              flush_every=10)
    first_size = path.stat().st_size

    with open(path, 'ab') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        at_open = writer.estimated_size()
      finally:
        writer.close()

    assert at_open == first_size


class TestFlushType:
  """Fact 4: what the flush scopes shalshelet maps flush() and sync() onto do.

  Section 6 makes flush() the visibility barrier for other processes. That
  is a claim about bytes reaching the kernel, so these tests read through a
  second descriptor rather than trusting the writer's own report: what the
  writing object believes it has written is exactly the thing in question.
  """

  def records_visible_through_a_second_descriptor(self, path) -> list:
    try:
      return [r.game_state_id for r in read_all(path)]
    except riegeli.RiegeliError:
      return []

  def test_flush_from_process_publishes_to_other_readers(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    with open(path, 'wb') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        writer.write_message(make_entry(1))
        before = self.records_visible_through_a_second_descriptor(path)
        writer.flush(riegeli.FlushType.FROM_PROCESS)
        after = self.records_visible_through_a_second_descriptor(path)
      finally:
        writer.close()

    assert before == []
    assert after == [1]

  def test_flush_from_object_does_not_publish_to_an_unowned_destination(
      self, tmp_path):
    """FROM_OBJECT closes the chunk but does not flush a destination it
    does not own, so the bytes stop in the Python buffer.

    shalshelet writes with owns_dest=False. Swapping flush() to FROM_OBJECT
    as an optimisation would leave readers seeing stale data with nothing
    reporting an error, so the difference is pinned rather than assumed.
    """
    path = tmp_path / 'log.riegeli'
    with open(path, 'wb') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        writer.write_message(make_entry(1))
        writer.flush(riegeli.FlushType.FROM_OBJECT)
        from_object = self.records_visible_through_a_second_descriptor(path)
        writer.flush(riegeli.FlushType.FROM_PROCESS)
        from_process = self.records_visible_through_a_second_descriptor(path)
      finally:
        writer.close()

    assert from_object == []
    assert from_process == [1]

  def test_flush_from_machine_also_publishes(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    with open(path, 'wb') as fp:
      writer = riegeli.RecordWriter(fp, owns_dest=False, options='transpose')
      try:
        writer.write_message(make_entry(1))
        writer.flush(riegeli.FlushType.FROM_MACHINE)
        visible = self.records_visible_through_a_second_descriptor(path)
      finally:
        writer.close()

    assert visible == [1]


class TestSkipAndResume:
  """Fact 5: damage costs a bounded region, not the rest of the file.

  This is what makes salvage possible: block headers every 64 KiB let a
  reader resynchronise after a damaged chunk instead of giving up.
  """

  def test_damage_in_the_middle_still_recovers_the_suffix(self, tmp_path):
    path = tmp_path / 'log.riegeli'
    count = 2000
    write_log(path, [make_entry(i, padding=1024) for i in range(1, count + 1)],
              flush_every=25)
    assert path.stat().st_size > 4 * BLOCK_SIZE, 'need several blocks'

    corrupt_byte(path, path.stat().st_size // 2)

    skipped = []
    records = read_all(path, recovery=skipped.append)
    recovered = [r.game_state_id for r in records]

    assert len(skipped) == 1
    assert recovered, 'nothing recovered at all'
    assert recovered[0] == 1, 'the prefix before the damage was lost'
    assert recovered[-1] == count, 'the suffix after the damage was lost'
    assert len(recovered) < count, 'expected the damaged chunk to be skipped'
    assert skipped[0].length < 4 * BLOCK_SIZE


def corrupt_byte(path: pathlib.Path, offset: int) -> None:
  with open(path, 'r+b') as fp:
    fp.seek(offset)
    original = fp.read(1)
    fp.seek(offset)
    fp.write(bytes([original[0] ^ 0xFF]))


def truncate_mid_chunk(path: pathlib.Path) -> None:
  """Cuts the file inside its final chunk, as a crash mid-flush would."""
  with open(path, 'r+b') as fp:
    fp.truncate(path.stat().st_size - 16)


if __name__ == '__main__':
  raise SystemExit(pytest.main(["-xv", __file__]))
