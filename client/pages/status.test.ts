/// <reference types="jest" />
import {create} from '@bufbuild/protobuf';
import {timestampFromMs} from '@bufbuild/protobuf/wkt';
import {
  GameStateSummarySchema,
  GetStatusResponseSchema,
  RatedRoundSchema,
} from 'proto/diagnostics_service_pb.js';
import {
  INITIAL_STATUS,
  MAX_GAME_STATES,
  ageSeconds,
  applyStatus,
  formatAge,
  requestFor,
  runContains,
  skillGroupChanges,
  timeline,
} from 'client/pages/status.js';
import {SkillGroupConfigurationSchema} from 'truescrub/proto/profile_pb.js';

function states(...ids: number[]) {
  return ids.map((id) => create(GameStateSummarySchema, {gameStateId: BigInt(id)}));
}

function rounds(...ids: number[]) {
  return ids.map((id) => create(RatedRoundSchema, {gameStateId: BigInt(id)}));
}

function ids(items: { gameStateId: bigint }[]) {
  return items.map((item) => Number(item.gameStateId));
}

describe('applyStatus', () => {
  it('prepends deltas newest first', () => {
    const first = applyStatus(INITIAL_STATUS, create(GetStatusResponseSchema, {
      gameStates: states(2, 1), rounds: rounds(1),
    }));
    const second = applyStatus(first, create(GetStatusResponseSchema, {
      gameStates: states(4, 3), rounds: rounds(3),
    }));
    expect(ids(second.gameStates)).toEqual([4, 3, 2, 1]);
    expect(ids(second.rounds)).toEqual([3, 1]);
  });

  it('replaces each list independently on reset', () => {
    const first = applyStatus(INITIAL_STATUS, create(GetStatusResponseSchema, {
      gameStates: states(2, 1), rounds: rounds(1),
    }));
    const second = applyStatus(first, create(GetStatusResponseSchema, {
      gameStates: states(9), gameStatesReset: true, rounds: rounds(3),
    }));
    expect(ids(second.gameStates)).toEqual([9]);
    expect(ids(second.rounds)).toEqual([3, 1]);
  });

  it('caps the kept history', () => {
    const many = Array.from({length: MAX_GAME_STATES + 5}, (_, i) => MAX_GAME_STATES + 5 - i);
    const next = applyStatus(INITIAL_STATUS, create(GetStatusResponseSchema, {gameStates: states(...many)}));
    expect(next.gameStates).toHaveLength(MAX_GAME_STATES);
    expect(Number(next.gameStates[0].gameStateId)).toBe(MAX_GAME_STATES + 5);
  });
});

describe('requestFor', () => {
  it('echoes both ids from the last response', () => {
    const state = applyStatus(INITIAL_STATUS, create(GetStatusResponseSchema, {
      gameStateLog: {lastGameStateId: 12n},
      updater: {lastProcessedGameStateId: 10n},
    }));
    expect(requestFor(state)).toEqual({lastGameStateId: 12n, lastProcessedGameStateId: 10n});
  });

  it('starts from zero before any response', () => {
    expect(requestFor(INITIAL_STATUS))
        .toEqual({lastGameStateId: 0n, lastProcessedGameStateId: 0n});
  });
});

describe('ages', () => {
  it('measures against the read time', () => {
    expect(ageSeconds(timestampFromMs(100_000), timestampFromMs(40_000))).toBe(60);
    expect(ageSeconds(timestampFromMs(100_000), undefined)).toBeUndefined();
  });

  it('formats', () => {
    expect(formatAge(undefined)).toBe('—');
    expect(formatAge(5)).toBe('5s');
    expect(formatAge(125)).toBe('2m 5s');
    expect(formatAge(3 * 3600 + 120)).toBe('3h 2m');
    expect(formatAge(3 * 86400)).toBe('3d');
  });
});

describe('timeline', () => {
  const at = (id: number, seconds: number, fields: object = {}) => create(GameStateSummarySchema, {
    gameStateId: BigInt(id), createTime: timestampFromMs(seconds * 1000), ...fields,
  });
  const end = (id: number, seconds: number) => at(id, seconds, {endsRound: true});
  const rated = (id: number) => create(RatedRoundSchema, {gameStateId: BigInt(id)});
  const shape = (entries: ReturnType<typeof timeline>) => entries.map((entry) => {
    switch (entry.kind) {
      case 'run': return `run ${entry.updates.map((u) => Number(u.gameStateId)).join(',')}`;
      case 'gap': return `gap ${entry.seconds}s`;
      case 'end': return `end ${Number(entry.gameStateId)}${entry.round ? ' rated' : ''}${entry.update ? '' : ' (not kept)'}`;
      case 'processed': return `processed ${Number(entry.through)}`;
    }
  });

  it('folds updates between round ends, newest first', () => {
    const states = [at(6, 6), end(5, 5), at(4, 4), at(3, 3), end(2, 2), at(1, 1)];
    expect(shape(timeline(states, [rated(2), rated(5)], 6n))).toEqual([
      'processed 6', 'run 6', 'end 5 rated', 'run 4,3', 'end 2 rated', 'run 1',
    ]);
  });

  it('splits runs at long pauses', () => {
    const states = [at(4, 100), at(3, 99), at(2, 10), at(1, 9)];
    expect(shape(timeline(states, [], 4n))).toEqual(['processed 4', 'run 4,3', 'gap 89s', 'run 2,1']);
  });

  it('draws the processed line where the updater stopped', () => {
    const states = [at(5, 5), end(4, 4), at(3, 3), at(2, 2)];
    expect(shape(timeline(states, [], 2n))).toEqual(['run 5', 'end 4', 'run 3', 'processed 2', 'run 2']);
  });

  it('keeps rounds whose updates are no longer kept, oldest last', () => {
    expect(shape(timeline([at(9, 9)], [rated(4), rated(7)], 9n))).toEqual([
      'processed 9', 'run 9', 'end 7 rated (not kept)', 'end 4 rated (not kept)',
    ]);
  });
});

describe('timeline keys', () => {
  const at = (id: number, fields: object = {}) =>
    create(GameStateSummarySchema, {gameStateId: BigInt(id), createTime: timestampFromMs(id * 1000), ...fields});
  const keys = (gameStates: ReturnType<typeof at>[]) => timeline(gameStates, [], 0n).map((entry) => entry.key);

  it('stay the same as new updates arrive and old ones drop off', () => {
    expect(keys([at(4), at(3), at(2, {endsRound: true}), at(1)]).slice(0, 2))
        .toEqual(keys([at(5), at(4), at(3), at(2, {endsRound: true})]));
    expect(keys([at(3), at(2), at(1)])).toEqual(keys([at(4), at(3), at(2)]));
  });
});

describe('skillGroupChanges', () => {
  const config = create(SkillGroupConfigurationSchema, {skillGroups: [
    {name: 'Silver', lowerBound: -Infinity},
    {name: 'Gold', lowerBound: 600},
  ]});
  const player = (playerId: number, before: number, after: number) => ({
    playerId: BigInt(playerId), skillBefore: {mmr: before}, skillAfter: {mmr: after},
  });

  it('lists only the players who moved to another skill group', () => {
    const round = create(RatedRoundSchema, {players: [
      player(1, 590, 610), player(2, 610, 595), player(3, 500, 520), player(4, 700, 690),
    ]});
    expect(skillGroupChanges(round, config).map(({player, skillGroup, up}) =>
        [Number(player.playerId), skillGroup, up])).toEqual([
      [1, 'Gold', true],
      [2, 'Silver', false],
    ]);
  });
});

describe('runContains', () => {
  it('still finds an opened run after it grows and its oldest updates drop off', () => {
    const opened = states(5, 4, 3);
    const anchor = opened[0].gameStateId;
    expect(runContains(states(7, 6, 5, 4), anchor)).toBe(true);
    expect(runContains(states(5), anchor)).toBe(true);
    expect(runContains(states(4, 3), anchor)).toBe(false);
    expect(runContains(states(8, 7), anchor)).toBe(false);
    expect(runContains([], anchor)).toBe(false);
  });
});
