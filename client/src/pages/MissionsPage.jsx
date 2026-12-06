import { useEffect, useMemo, useState } from 'react';
import Alert from '../components/ui/Alert';
import CameraFeed from '../components/missions/CameraFeed';
import DroneCard from '../components/missions/DroneCard';
import FleetMap from '../components/missions/FleetMap';
import TelemetryChart from '../components/missions/TelemetryChart';
import { SENSORS, formatAge, groupByDrone, isOnline } from '../components/missions/telemetry';
import { usePolling } from '../hooks/usePolling';
import { MISSIONS_API_URL, missionsService } from '../services/missionsService';

const FLEET_POLL_MS = 2000;
const HISTORY_POLL_MS = 3000;
const HISTORY_WINDOW_MS = 2 * 60 * 1000;

function useNow(intervalMs = 1000) {
    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        const id = setInterval(() => setNow(Date.now()), intervalMs);
        return () => clearInterval(id);
    }, [intervalMs]);
    return now;
}

function apiError(error) {
    if (!error) return null;
    if (error.response?.status === 503) return 'The database is waking up (Aurora auto-pause), retrying…';
    if (error.response) return `Telemetry API answered ${error.response.status}.`;
    return 'Telemetry API is unreachable.';
}

function NotConfigured() {
    return (
        <div className="container mx-auto px-4 py-16 max-w-2xl">
            <h1 className="text-3xl font-bold text-brand-orange mb-4">Missions</h1>
            <p className="mb-4">The telemetry API address is not set for this build.</p>
            <pre className="p-4 rounded-xl bg-[var(--muted)]/30 text-sm overflow-x-auto">
                VITE_MISSIONS_API_URL=$(terraform -chdir=emulator/infra output -raw api_url) npm run dev
            </pre>
        </div>
    );
}

export default function MissionsPage() {
    if (!missionsService.isConfigured()) return <NotConfigured />;
    return <Missions />;
}

function Missions() {
    const now = useNow();
    const [selectedId, setSelectedId] = useState(null);
    const [source, setSource] = useState('rds');

    const fleet = usePolling((signal) => missionsService.getSensors({ signal }), FLEET_POLL_MS);
    const drones = useMemo(() => groupByDrone(fleet.data ?? []), [fleet.data]);
    const activeId = selectedId ?? drones[0]?.id ?? null;
    const active = drones.find((d) => d.id === activeId);

    const history = usePolling(
        async (signal) => {
            if (!activeId) return {};
            const to = new Date();
            const from = new Date(to.getTime() - HISTORY_WINDOW_MS);
            const entries = await Promise.all(
                Object.keys(SENSORS).map(async (type) => [
                    type,
                    await missionsService.getHistory(`${activeId}-${type}`, {
                        from: from.toISOString(),
                        to: to.toISOString(),
                        limit: 600,
                        source,
                        signal,
                    }),
                ])
            );
            return Object.fromEntries(entries);
        },
        HISTORY_POLL_MS,
        [activeId, source]
    );

    const trail = useMemo(
        () => [...(history.data?.altitude ?? [])].reverse().map((r) => r.location).filter((l) => l?.lat != null),
        [history.data]
    );
    const onlineCount = drones.filter((d) => isOnline(d, now)).length;
    const error = apiError(fleet.error ?? history.error);

    return (
        <div className="container mx-auto px-4 py-8">
            <div className="flex flex-wrap items-end justify-between gap-4 mb-6">
                <div>
                    <h1 className="text-3xl font-bold text-brand-orange">Missions</h1>
                    <p className="opacity-70 text-sm mt-1">
                        Live MAVLink telemetry of the survey fleet — reporting only, no command link.
                    </p>
                </div>
                <div className="flex items-center gap-4 text-sm">
                    <span className="flex items-center gap-2">
                        <span className={`w-2 h-2 rounded-full ${onlineCount ? 'bg-emerald-500 animate-pulse' : 'bg-gray-500'}`} />
                        {onlineCount}/{drones.length} reporting
                    </span>
                    <span className="opacity-60">updated {formatAge(now - (fleet.updatedAt ?? NaN))}</span>
                </div>
            </div>

            {error && <Alert>{error}</Alert>}

            {fleet.loading && !fleet.data ? (
                <p className="opacity-60">Loading fleet…</p>
            ) : drones.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-[var(--muted)] p-10 text-center opacity-70">
                    No drone has reported yet. Start the emulator: <code>python -m drone_emulator --env-file .env</code>
                </div>
            ) : (
                <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
                    <section className="space-y-3" aria-label="Fleet">
                        {drones.map((d) => (
                            <DroneCard key={d.id} drone={d} selected={d.id === activeId} onSelect={setSelectedId} now={now} />
                        ))}
                    </section>

                    <section className="space-y-4" aria-label="Selected drone">
                        <FleetMap drones={drones} trail={trail} selectedId={activeId} onSelect={setSelectedId} now={now} />

                        <div className="flex items-center justify-between">
                            <h2 className="font-mono font-bold text-xl" style={{ color: active?.color }}>
                                {active?.id.toUpperCase()}
                            </h2>
                            <div className="flex rounded-full border border-[var(--muted)] p-0.5 text-xs" role="group" aria-label="History source">
                                {[
                                    ['rds', 'Aurora'],
                                    ['dynamodb', 'DynamoDB raw'],
                                ].map(([value, label]) => (
                                    <button
                                        key={value}
                                        type="button"
                                        onClick={() => setSource(value)}
                                        className={`px-3 py-1 rounded-full transition-colors ${source === value ? 'bg-brand-orange text-black' : 'hover:text-brand-orange'}`}
                                    >
                                        {label}
                                    </button>
                                ))}
                            </div>
                        </div>

                        <div className="grid gap-3 sm:grid-cols-2">
                            {Object.keys(SENSORS).map((type) => (
                                <TelemetryChart key={type} sensorType={type} rows={normalizeRows(type, history.data?.[type], source)} color={active?.color} />
                            ))}
                            <CameraFeed camera={active?.sensors.camera} now={now} />
                        </div>
                    </section>
                </div>
            )}

            <p className="mt-8 text-xs opacity-50">API: {MISSIONS_API_URL}</p>
        </div>
    );
}

function normalizeRows(type, rows, source) {
    if (!rows || source !== 'dynamodb') return rows;
    const div = { altitude: 1000, battery: 1000 }[type] ?? 1;
    return rows.map((r) => ({ ...r, value: r.value / div, status: 'ok', flags: [] }));
}
