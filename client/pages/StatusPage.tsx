import React, {useState} from 'react';
import type {Transport} from '@connectrpc/connect';
import {callUnaryMethod, useTransport} from '@connectrpc/connect-query';
import {queryOptions, useQuery, useQueryClient} from '@tanstack/react-query';
import type {QueryClient} from '@tanstack/react-query';
import {createRoute} from '@tanstack/react-router';
import {rootRoute} from 'client/RootRoute.js';
import {getStatus} from 'proto/diagnostics_service-DiagnosticsService_connectquery.js';
import type {GameStateSummary, RatedRound} from 'proto/diagnostics_service_pb.js';
import {
  INITIAL_STATUS,
  ageSeconds,
  applyStatus,
  formatAge,
  requestFor,
  runContains,
  skillGroupChanges,
  timeline,
} from 'client/pages/status.js';
import type {StatusState, TimelineEntry} from 'client/pages/status.js';
import {fromJson} from '@bufbuild/protobuf';
import {SkillGroupConfigurationSchema} from 'truescrub/proto/profile_pb.js';
import skillGroupsJson from 'truescrub/proto/skill_groups.json';
import {timestampDate} from '@bufbuild/protobuf/wkt';
import type {Timestamp} from '@bufbuild/protobuf/wkt';
import {ErrorState} from 'client/components/ErrorState.js';
import {LoadingState} from 'client/components/LoadingState.js';

const POLL_INTERVAL_MS = 2000;

const STATUS_QUERY_KEY = ['diagnostics', 'status'] as const;

/**
 * Each poll resumes from the cached state, so the cache holds the lists
 * accumulated across responses rather than a single response.
 */
export const statusQueryOptions = (transport: Transport, queryClient: QueryClient) => queryOptions({
  queryKey: STATUS_QUERY_KEY,
  queryFn: async ({signal}): Promise<StatusState> => {
    const previous = queryClient.getQueryData<StatusState>(STATUS_QUERY_KEY) ?? INITIAL_STATUS;
    const response = await callUnaryMethod(transport, getStatus, requestFor(previous), {signal});
    return applyStatus(previous, response);
  },
  refetchInterval: POLL_INTERVAL_MS,
  structuralSharing: false,
});

export const statusRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: '/status',
  component: StatusPage,
});

function ageClass(seconds: number | undefined, warnAfter: number, failAfter: number): string {
  if (seconds === undefined || seconds >= failAfter) {
    return 'text-red-400';
  }
  return seconds >= warnAfter ? 'text-amber-400' : 'text-slate-50';
}

function ago(readTime: Timestamp | undefined, time: Timestamp | undefined): string {
  const seconds = ageSeconds(readTime, time);
  return seconds === undefined ? 'never' : `${formatAge(seconds)} ago`;
}

function HealthCard({title, headline, headlineClass, detail}: {
  title: string;
  headline: string;
  headlineClass: string;
  detail: string;
}) {
  return (
      <div className="glass-panel rounded-xl p-5">
        <div className="text-slate-400 text-sm mb-1">{title}</div>
        <div className={`text-2xl font-semibold ${headlineClass}`}>{headline}</div>
        <div className="text-slate-400 text-sm mt-1">{detail}</div>
      </div>
  );
}

const SKILL_GROUPS = fromJson(SkillGroupConfigurationSchema, skillGroupsJson);

const GRID = 'grid grid-cols-[6rem_1.5rem_6.5rem_minmax(0,1fr)] lg:grid-cols-[6rem_1.5rem_6.5rem_19rem_minmax(0,1fr)] gap-x-4';

const BELOW = 'col-start-4 col-end-[-1] lg:col-start-3';

function clock(time: Timestamp | undefined): string {
  return time ? timestampDate(time).toLocaleTimeString() : '';
}

function Time({time, className}: { time: Timestamp | undefined; className: string }) {
  return <div className={`${className} text-sm text-slate-400 tabular-nums whitespace-nowrap`}>{clock(time)}</div>;
}

function Spine({dot, red}: { dot?: boolean; red?: boolean }) {
  return (
      <div className="relative">
        {red && <div className="absolute left-[11px] top-0 bottom-0 w-0.5 bg-red-400"/>}
        {dot && <div className="absolute left-[6px] top-[14px] w-3 h-3 rounded-full bg-slate-200 ring-[3px] ring-dark-card"/>}
      </div>
  );
}

function Ids({className, children}: { className: string; children: React.ReactNode }) {
  return <div className={`${className} text-sm text-slate-500 font-mono whitespace-nowrap`}>{children}</div>;
}

type Side = 'CT' | 'T';

function sides(winTeam: string | undefined): { won?: Side; lost?: Side } {
  if (winTeam === 'CT') {
    return {won: 'CT', lost: 'T'};
  }
  return winTeam === 'T' ? {won: 'T', lost: 'CT'} : {};
}

function SideDot({side}: { side: Side | undefined }) {
  if (side === undefined) {
    return <span className="inline-block w-2 h-2 shrink-0" aria-hidden="true"/>;
  }
  return (
      <span role="img" aria-label={side} title={side}
            className={`inline-block w-2 h-2 shrink-0 rounded-full ${side === 'CT' ? 'bg-sky-400' : 'bg-yellow-400'}`}/>
  );
}

function Players({update}: { update: GameStateSummary }) {
  return update.allplayersPresent
      ? <span>{update.ctPlayerCount}v{update.tPlayerCount}</span>
      : <span className="text-slate-500">no player list</span>;
}

function RawUpdates({updates}: { updates: GameStateSummary[] }) {
  const th = 'py-1 px-3 font-normal text-xs text-slate-400 uppercase tracking-wider text-left';
  const td = 'py-0.5 px-3';
  return (
      <div className="mb-2 max-h-64 overflow-y-auto">
        <table className="text-sm text-slate-400 tabular-nums whitespace-nowrap">
          <thead className="sticky top-0 bg-dark-card">
          <tr>
            <th className={`${th} pl-0`}>Update</th>
            <th className={th}>Time</th>
            <th className={th}>Map</th>
            <th className={th}>Map phase</th>
            <th className={th}>Round</th>
            <th className={th}>Round phase</th>
            <th className={th}>Score</th>
            <th className={th}>Players</th>
          </tr>
          </thead>
          <tbody>
          {updates.map((update) => (
              <tr key={update.gameStateId.toString()}>
                <td className={`${td} pl-0 font-mono text-slate-500`}>#{update.gameStateId.toString()}</td>
                <td className={td}>{clock(update.createTime)}</td>
                <td className={td}>{update.mapName || '—'}</td>
                <td className={td}>{update.mapPhase || '—'}</td>
                <td className={`${td} text-right`}>{update.mapRound}</td>
                <td className={td}>{update.roundPhase || '—'}</td>
                <td className={td}>CT {update.ctScore} – T {update.tScore}</td>
                <td className={td}><Players update={update}/></td>
              </tr>
          ))}
          </tbody>
        </table>
      </div>
  );
}

function RoundEndRaw({entry}: { entry: Extract<TimelineEntry, { kind: 'end' }> }) {
  const update = entry.update;
  return (
      <div className="py-2 leading-6 min-w-0">
        {update === undefined
            ? <div className="text-slate-100">Round over</div>
            : <div className="text-slate-100">
              Round {update.mapRound}:{' '}
              {update.winTeam
                  ? <><SideDot side={sides(update.winTeam).won}/> {update.winTeam} won</>
                  : 'no winner'},
              {' '}<span className="tabular-nums">CT {update.ctScore} – T {update.tScore}</span>
            </div>}
        <div className="text-sm text-slate-400">
          {update === undefined
              ? <>{entry.round?.mapName || 'No map'}, {entry.round?.players.length ?? 0} players</>
              : <>{update.mapName || 'No map'}, <Players update={update}/></>}
        </div>
      </div>
  );
}

function change(player: RatedRound['players'][number]): number {
  return Math.round(player.skillAfter?.mmr ?? 0) - Math.round(player.skillBefore?.mmr ?? 0);
}

function Change({player}: { player: RatedRound['players'][number] }) {
  const delta = change(player);
  return (
      <span className="tabular-nums text-slate-400">
        {delta >= 0 ? '+' : '−'}{Math.abs(delta)}
      </span>
  );
}

function Result({label, side, players}: { label: string; side: Side | undefined; players: RatedRound['players'] }) {
  return (
      <div className="flex gap-2 text-sm">
        <span className="w-12 shrink-0 flex items-center gap-1.5 text-slate-500"><SideDot side={side}/>{label}</span>
        <span className="text-slate-300">
          {players.map((p, i) => (
              <span key={p.playerId.toString()} className="whitespace-nowrap">
                {i > 0 && <span className="text-slate-500">, </span>}
                <a href={`/profiles/${p.playerId.toString()}`} className="hover:underline">{p.steamName}</a>
                {' '}<Change player={p}/>
                {p.mvp && <span className="ml-1.5 text-xs text-slate-400 uppercase tracking-wider">MVP</span>}
              </span>
          ))}
        </span>
      </div>
  );
}

function PlayerStats({players, winTeam}: { players: RatedRound['players']; winTeam: string | undefined }) {
  const {won, lost} = sides(winTeam);
  const th = 'py-1.5 px-3 font-normal text-xs text-slate-400 uppercase tracking-wider';
  const sorted = [...players].sort((a, b) => Number(b.won) - Number(a.won));
  return (
      <table className="mb-3 text-sm text-slate-300 tabular-nums border-collapse">
        <thead>
        <tr className="border-b border-dark-border">
          <th className={`${th} pl-0 text-left`}>Player</th>
          <th className={`${th} text-left`}>Result</th>
          <th className={`${th} text-right`}>Rating</th>
          <th className={`${th} text-right`}>Change</th>
          <th className={`${th} text-right`}>Kills</th>
          <th className={`${th} text-right`}>Assists</th>
          <th className={`${th} text-right`}>Headshots</th>
          <th className={`${th} text-right`}>Damage</th>
          <th className={`${th} text-left`}>Survived</th>
        </tr>
        </thead>
        <tbody>
        {sorted.map((p) => (
            <tr key={p.playerId.toString()} className="border-b border-dark-border/50 last:border-0">
              <td className="py-1 pr-3">
                {p.steamName}
                {p.mvp && <span className="ml-1.5 text-xs text-slate-400 uppercase tracking-wider">MVP</span>}
              </td>
              <td className="py-1 px-3">
                <span className="flex items-center gap-1.5"><SideDot side={p.won ? won : lost}/>{p.won ? 'Won' : 'Lost'}</span>
              </td>
              <td className="py-1 px-3 text-right">{Math.round(p.skillAfter?.mmr ?? 0)}</td>
              <td className="py-1 px-3 text-right"><Change player={p}/></td>
              <td className="py-1 px-3 text-right">{p.kills}</td>
              <td className="py-1 px-3 text-right">{p.assists}</td>
              <td className="py-1 px-3 text-right">{p.headshots}</td>
              <td className="py-1 px-3 text-right">{p.damage}</td>
              <td className="py-1 px-3">{p.survived ? 'Yes' : 'No'}</td>
            </tr>
        ))}
        </tbody>
      </table>
  );
}

function RoundEndProcessed({entry, showSeason, expanded, onToggle}: {
  entry: Extract<TimelineEntry, { kind: 'end' }>;
  showSeason: boolean;
  expanded: boolean;
  onToggle: () => void;
}) {
  if (entry.round) {
    const players = entry.round.players;
    const {won, lost} = sides(entry.update?.winTeam);
    return (
        <div className="py-2 leading-6 flex items-start gap-4">
          <div className="flex flex-col min-w-0 flex-1">
            {showSeason && <span className="text-sm text-slate-400">Season {entry.round.seasonId}</span>}
            <Result label="Won" side={won} players={players.filter((p) => p.won)}/>
            <Result label="Lost" side={lost} players={players.filter((p) => !p.won)}/>
            {skillGroupChanges(entry.round, SKILL_GROUPS).map(({player, skillGroup, up}) => (
                <span key={player.playerId.toString()} className="text-sm text-slate-300">
                  {player.steamName} moved {up ? 'up' : 'down'} to {skillGroup}
                </span>
            ))}
          </div>
          <button type="button" onClick={onToggle} className="text-sm text-brand-500 hover:text-brand-100 whitespace-nowrap">
            {expanded ? 'Hide stats' : 'Stats'}
          </button>
        </div>
    );
  }
  if (!entry.processed) {
    return <div className="py-2 leading-6 text-sm text-amber-400">Not rated yet</div>;
  }
  return <div className="py-2 leading-6 text-sm text-red-400">✕ Not rated</div>;
}

function TimelineRow({entry, showSeason, expanded, onToggle}: {
  entry: TimelineEntry;
  showSeason: boolean;
  expanded: boolean;
  onToggle: () => void;
}) {
  switch (entry.kind) {
    case 'processed':
      return (
          <div className="relative flex items-center gap-3 py-1 text-sm text-slate-400">
            <span className="flex-1 h-px bg-slate-500"/>
            <span>Processed up to #{entry.through.toString()}</span>
            <span className="w-10 h-px bg-slate-500"/>
          </div>
      );
    case 'gap':
      return (
          <div className={GRID}>
            <Time time={entry.before.createTime} className="py-1"/>
            <Spine red/>
            <div/>
            <div className="py-1 text-sm text-red-400 col-end-[-1]">No data for {formatAge(entry.seconds)}</div>
          </div>
      );
    case 'end':
      return (
          <div className={`${GRID} border-t border-dark-border/60`}>
            <Time time={entry.update?.createTime ?? entry.round?.createTime} className="py-2 leading-6"/>
            <Spine dot/>
            <Ids className="py-2 leading-6">#{entry.gameStateId.toString()}</Ids>
            <RoundEndRaw entry={entry}/>
            <div className="col-start-4 col-end-[-1] lg:col-start-auto lg:col-end-auto">
              <RoundEndProcessed entry={entry} showSeason={showSeason} expanded={expanded} onToggle={onToggle}/>
            </div>
            {expanded && entry.round && <div className={BELOW}><PlayerStats players={entry.round.players} winTeam={entry.update?.winTeam}/></div>}
          </div>
      );
    case 'run': {
      const newest = entry.updates[0];
      const oldest = entry.updates[entry.updates.length - 1];
      const count = entry.updates.length;
      const span = ageSeconds(newest.createTime, oldest.createTime) ?? 0;
      return (
          <div className={`${GRID} border-t border-dark-border/60`}>
            <Time time={newest.createTime} className="py-1"/>
            <Spine/>
            <Ids className="py-1">
              {count === 1 ? `#${newest.gameStateId.toString()}` : `#${oldest.gameStateId.toString()}–${newest.gameStateId.toString()}`}
            </Ids>
            <div className="py-1 flex items-center gap-3 text-sm text-slate-400">
              <span>{count === 1 ? '1 update' : `${count} updates in ${formatAge(span)}`}</span>
              <button type="button" onClick={onToggle} className="text-brand-500 hover:text-brand-100">
                {expanded ? 'Hide' : 'Show'}
              </button>
            </div>
            <div className="hidden lg:block py-1 text-sm text-slate-500">{entry.processed ? '' : 'Not processed yet'}</div>
            {expanded && (
                <div className={BELOW}><RawUpdates updates={entry.updates}/></div>
            )}
          </div>
      );
    }
  }
}

export function StatusPage(): React.JSX.Element {
  const transport = useTransport();
  const queryClient = useQueryClient();
  const {data: state, error, isRefetchError} = useQuery(statusQueryOptions(transport, queryClient));
  const [opened, setOpened] = useState<readonly bigint[]>([]);

  if (state === undefined) {
    return error
        ? <ErrorState message={error.message}/>
        : <LoadingState message="Loading status…"/>;
  }

  const {readTime, gameStateLog, updater} = state;
  const waitingAge = ageSeconds(readTime, updater?.firstUnprocessedCreateTime);
  const lastProcessed = updater?.lastProcessedGameStateId ?? BigInt(0);
  const waiting = (gameStateLog?.lastGameStateId ?? BigInt(0)) - lastProcessed;
  const entries = timeline(state.gameStates, state.rounds, lastProcessed);
  const covers = (entry: TimelineEntry, id: bigint) =>
      (entry.kind === 'run' && runContains(entry.updates, id))
      || (entry.kind === 'end' && entry.gameStateId === id);
  const openedFor = (entry: TimelineEntry, ids: readonly bigint[]) => ids.some((id) => covers(entry, id));
  const seasons = new Set(state.rounds.map((round) => round.seasonId));
  const isOpen = (entry: TimelineEntry) => openedFor(entry, opened);
  const toggle = (entry: TimelineEntry) => {
    if (entry.kind !== 'run' && entry.kind !== 'end') {
      return;
    }
    const id = entry.kind === 'run' ? entry.updates[0].gameStateId : entry.gameStateId;
    setOpened((ids) => (openedFor(entry, ids) ? ids.filter((open) => !covers(entry, open)) : [...ids, id]));
  };

  return (
      <div className="flex flex-col gap-6">
        <div>
          <h1 className="text-4xl font-bold text-white mb-2">Status</h1>
          <p className="text-slate-400">Game data as it comes in, and the ratings it produces.</p>
          {isRefetchError && (
              <p className="text-red-400 mt-2">Can't reach the server. This is the last data we got.</p>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <HealthCard
              title="Game data"
              headline={gameStateLog?.lastCreateTime ? `Last update ${ago(readTime, gameStateLog.lastCreateTime)}` : 'No updates yet'}
              headlineClass="text-slate-50"
              detail={`${(gameStateLog?.lastGameStateId ?? BigInt(0)).toLocaleString()} updates so far`}/>
          <HealthCard
              title="Ratings"
              headline={updater?.firstUnprocessedCreateTime
                  ? `Behind by ${waiting.toLocaleString()} ${waiting === BigInt(1) ? 'update' : 'updates'}`
                  : 'Up to date'}
              headlineClass={updater?.firstUnprocessedCreateTime ? ageClass(waitingAge, 10, 60) : 'text-slate-50'}
              detail={updater?.firstUnprocessedCreateTime
                  ? `Waiting ${formatAge(waitingAge)}. Last processed ${ago(readTime, updater?.progressUpdateTime)}.`
                  : `Last processed ${ago(readTime, updater?.progressUpdateTime)}.`}/>
        </div>

        <section className="glass-panel rounded-2xl px-6 pt-2 pb-3">
          <div className={`${GRID} py-3 text-xs text-slate-400 uppercase tracking-wider`}>
            <span>Time</span>
            <span/>
            <span>Update</span>
            <span>Game data</span>
            <span className="hidden lg:block">
              {seasons.size === 1 ? `Ratings, season ${[...seasons][0]}` : 'Ratings'}
            </span>
          </div>
          {entries.length === 0
              ? <p className="text-slate-400 py-4">No game data yet.</p>
              : (
                  <div className="relative">
                    <div className="absolute left-[calc(7rem+11px)] top-0 bottom-0 w-0.5 bg-slate-600"/>
                    {entries.map((entry) => (
                        <TimelineRow key={entry.key} entry={entry} showSeason={seasons.size > 1}
                                     expanded={isOpen(entry)} onToggle={() => toggle(entry)}/>
                    ))}
                  </div>
              )}
        </section>
      </div>
  );
}
