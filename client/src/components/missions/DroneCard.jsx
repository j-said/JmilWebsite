import { FLAG_LABELS, STATUS_STYLES, formatAge, formatValue, isOnline } from './telemetry';

export default function DroneCard({ drone, selected, onSelect, now }) {
    const online = isOnline(drone, now);
    const flags = [...new Set(['altitude', 'battery', 'airspeed'].flatMap((t) => drone.sensors[t]?.flags ?? []))];
    const worst = ['anomaly', 'warning'].find((s) => ['altitude', 'battery', 'airspeed'].some((t) => drone.sensors[t]?.status === s)) ?? 'ok';

    return (
        <button
            type="button"
            onClick={() => onSelect(drone.id)}
            className={`text-left w-full rounded-2xl border p-4 transition-all duration-200 ${
                selected ? 'border-brand-orange bg-brand-orange/10 shadow-lg' : 'border-[var(--muted)] hover:border-brand-orange/60'
            }`}
        >
            <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-2">
                    <span className="w-3 h-3 rounded-full" style={{ background: online ? drone.color : '#6b7280' }} />
                    <span className="font-mono font-bold text-lg">{drone.id.toUpperCase()}</span>
                </div>
                <span className={`text-xs px-2 py-0.5 rounded-full border ${online ? STATUS_STYLES[worst] : 'border-[var(--muted)] opacity-60'}`}>
                    {online ? worst : 'offline'}
                </span>
            </div>

            <dl className="grid grid-cols-3 gap-2 font-mono text-sm">
                {['altitude', 'battery', 'airspeed'].map((type) => (
                    <div key={type}>
                        <dt className="text-[10px] uppercase tracking-wider opacity-60">{type}</dt>
                        <dd className={drone.sensors[type]?.status === 'anomaly' ? 'text-red-500' : ''}>
                            {formatValue(type, drone.sensors[type]?.value)}
                        </dd>
                    </div>
                ))}
            </dl>

            <div className="mt-3 flex flex-wrap items-center gap-1.5 min-h-6">
                {flags.map((f) => (
                    <span key={f} className="text-[11px] px-2 py-0.5 rounded-full bg-red-500/10 text-red-500">
                        {FLAG_LABELS[f] ?? f}
                    </span>
                ))}
                <span className="ml-auto text-xs opacity-60">{formatAge(now - drone.lastSeen)}</span>
            </div>
        </button>
    );
}
