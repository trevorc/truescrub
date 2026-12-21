import {timestampMs} from '@bufbuild/protobuf/wkt';
import type {Timestamp} from '@bufbuild/protobuf/wkt';
import type {
  GameStateLogStatus,
  GameStateSummary,
  GetStatusRequest,
  GetStatusResponse,
  RatedRound,
  UpdaterStatus,
} from 'proto/diagnostics_service_pb.js';
import type {SkillGroupConfiguration} from 'truescrub/proto/profile_pb.js';
import {skillGroupName} from 'client/pages/skill_group.js';

export const MAX_GAME_STATES = 200;
export const MAX_ROUNDS = 50;

export interface StatusState {
  readTime?: Timestamp;
  gameStateLog?: GameStateLogStatus;
  updater?: UpdaterStatus;
  gameStates: GameStateSummary[];
  rounds: RatedRound[];
}

export const INITIAL_STATUS: StatusState = {gameStates: [], rounds: []};

type StatusRequest = Pick<GetStatusRequest, 'lastGameStateId' | 'lastProcessedGameStateId'>;

/**
 * The request that resumes from the accumulated state: both ids it last saw
 * are echoed back.
 */
export function requestFor(state: StatusState): StatusRequest {
  return {
    lastGameStateId: state.gameStateLog?.lastGameStateId ?? BigInt(0),
    lastProcessedGameStateId: state.updater?.lastProcessedGameStateId ?? BigInt(0),
  };
}

function merge<T>(newest: T[], previous: T[], reset: boolean, max: number): T[] {
  return (reset ? newest : [...newest, ...previous]).slice(0, max);
}

/**
 * Folds a response into the accumulated lists. Both lists are newest first;
 * a reset flag means the server could not send a delta, so the list restarts.
 */
export function applyStatus(state: StatusState, response: GetStatusResponse): StatusState {
  return {
    readTime: response.readTime,
    gameStateLog: response.gameStateLog,
    updater: response.updater,
    gameStates: merge(response.gameStates, state.gameStates,
        response.gameStatesReset, MAX_GAME_STATES),
    rounds: merge(response.rounds, state.rounds, response.roundsReset, MAX_ROUNDS),
  };
}

/**
 * Seconds between a timestamp and the server's read time, so a viewer's
 * clock cannot skew it.
 */
export function ageSeconds(readTime: Timestamp | undefined, time: Timestamp | undefined): number | undefined {
  if (readTime === undefined || time === undefined) {
    return undefined;
  }
  return Math.max(0, Math.round((timestampMs(readTime) - timestampMs(time)) / 1000));
}

export function formatAge(seconds: number | undefined): string {
  if (seconds === undefined) {
    return '—';
  }
  if (seconds < 60) {
    return `${seconds}s`;
  }
  if (seconds < 3600) {
    return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
  }
  if (seconds < 86400) {
    return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  }
  return `${Math.floor(seconds / 86400)}d`;
}

/** A pause longer than this between two updates gets its own entry. */
export const GAP_SECONDS = 20;

export type TimelineEntry =
    | { kind: 'run'; key: string; updates: GameStateSummary[]; processed: boolean }
    | { kind: 'gap'; key: string; seconds: number; before: GameStateSummary; processed: boolean }
    | { kind: 'end'; key: string; gameStateId: bigint; update?: GameStateSummary; round?: RatedRound; processed: boolean }
    | { kind: 'processed'; key: string; through: bigint };

function secondsBetween(earlier: Timestamp | undefined, later: Timestamp | undefined): number {
  if (earlier === undefined || later === undefined) {
    return 0;
  }
  return Math.round((timestampMs(later) - timestampMs(earlier)) / 1000);
}

/**
 * Lays the kept updates out newest first. Each update that ends a round is
 * its own entry, paired with the round recorded from it. The updates between
 * fold into runs, split wherever the game paused for longer than GAP_SECONDS
 * and wherever the updater's position falls, so that the processed line lands
 * between entries. Rounds whose updates are no longer kept come last.
 */
export function timeline(
    gameStates: GameStateSummary[],
    rounds: RatedRound[],
    lastProcessedGameStateId: bigint,
): TimelineEntry[] {
  const roundsByEnd = new Map(rounds.map((round) => [round.gameStateId, round]));
  const oldestFirst: TimelineEntry[] = [];
  let run: GameStateSummary[] = [];
  const flush = () => {
    if (run.length > 0) {
      const newest = run[run.length - 1];
      oldestFirst.push({
        kind: 'run',
        key: `run after ${oldestFirst[oldestFirst.length - 1]?.key ?? 'the oldest kept'}`,
        updates: [...run].reverse(),
        processed: newest.gameStateId <= lastProcessedGameStateId,
      });
      run = [];
    }
  };
  let previous: GameStateSummary | undefined;
  for (const update of [...gameStates].reverse()) {
    if (previous !== undefined) {
      const pause = secondsBetween(previous.createTime, update.createTime);
      if (pause > GAP_SECONDS) {
        flush();
        oldestFirst.push({
          kind: 'gap',
          key: `gap-${update.gameStateId.toString()}`,
          seconds: pause,
          before: update,
          processed: update.gameStateId <= lastProcessedGameStateId,
        });
      } else if (previous.gameStateId <= lastProcessedGameStateId && update.gameStateId > lastProcessedGameStateId) {
        flush();
      }
    }
    if (update.endsRound) {
      flush();
      oldestFirst.push({
        kind: 'end',
        key: `end-${update.gameStateId.toString()}`,
        gameStateId: update.gameStateId,
        update,
        round: roundsByEnd.get(update.gameStateId),
        processed: update.gameStateId <= lastProcessedGameStateId,
      });
      roundsByEnd.delete(update.gameStateId);
    } else {
      run.push(update);
    }
    previous = update;
  }
  flush();

  const older: TimelineEntry[] = [...roundsByEnd.values()]
      .sort((a, b) => (a.gameStateId < b.gameStateId ? -1 : 1))
      .map((round) => ({
        kind: 'end', key: `end-${round.gameStateId.toString()}`, gameStateId: round.gameStateId, round, processed: true,
      }));

  const entries = [...older, ...oldestFirst].reverse();
  const firstProcessed = entries.findIndex((entry) => entry.kind !== 'processed' && entry.processed);
  if (firstProcessed >= 0) {
    entries.splice(firstProcessed, 0, {kind: 'processed', key: 'processed', through: lastProcessedGameStateId});
  }
  return entries;
}

/**
 * Whether a run covers the given update. Runs regroup as updates arrive and
 * old ones drop off, so an open run is remembered by an update inside it
 * rather than by the run itself.
 */
export function runContains(updates: GameStateSummary[], gameStateId: bigint): boolean {
  return updates.length > 0
      && updates[updates.length - 1].gameStateId <= gameStateId
      && gameStateId <= updates[0].gameStateId;
}

export interface SkillGroupChange {
  player: RatedRound['players'][number];
  skillGroup: string;
  up: boolean;
}

/** The players whose skill group after the round differs from before it. */
export function skillGroupChanges(round: RatedRound, config: SkillGroupConfiguration): SkillGroupChange[] {
  return round.players.flatMap((player) => {
    const before = player.skillBefore?.mmr ?? 0;
    const after = player.skillAfter?.mmr ?? 0;
    const skillGroup = skillGroupName(after, config);
    return skillGroup === skillGroupName(before, config) ? [] : [{player, skillGroup, up: after > before}];
  });
}
