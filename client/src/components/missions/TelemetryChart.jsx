import { SENSORS } from './telemetry';

const W = 320;
const H = 110;
const PAD = { l: 34, r: 6, t: 8, b: 16 };

export default function TelemetryChart({ sensorType, rows, color }) {
    const spec = SENSORS[sensorType];
    const points = [...(rows ?? [])].reverse();
    const latest = rows?.[0];

    let body = <text x={W / 2} y={H / 2} textAnchor="middle" fontSize="12" fill="currentColor" opacity="0.5">no data</text>;
    if (points.length > 1) {
        const t0 = Date.parse(points[0].measured_at);
        const t1 = Date.parse(points.at(-1).measured_at);
        const values = points.map((p) => p.value);
        let lo = Math.min(...values, spec.limit * 0.9);
        let hi = Math.max(...values, spec.limit * 1.05);
        if (sensorType === 'altitude' || sensorType === 'airspeed') lo = Math.min(0, lo);
        if (hi - lo < 1) hi = lo + 1;
        const x = (t) => PAD.l + ((t - t0) / Math.max(t1 - t0, 1)) * (W - PAD.l - PAD.r);
        const y = (v) => PAD.t + (1 - (v - lo) / (hi - lo)) * (H - PAD.t - PAD.b);
        const line = points.map((p) => `${x(Date.parse(p.measured_at)).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ');
        const issues = points.filter((p) => p.status === 'anomaly');
        const seconds = Math.round((t1 - t0) / 1000);

        body = (
            <>
                <line x1={PAD.l} x2={W - PAD.r} y1={y(spec.limit)} y2={y(spec.limit)} stroke="#ef4444" strokeDasharray="4 4" strokeWidth="1" />
                <text x={W - PAD.r} y={y(spec.limit) - 3} textAnchor="end" fontSize="9" fill="#ef4444">{spec.limitLabel}</text>
                <polyline points={line} fill="none" stroke={color} strokeWidth="1.75" strokeLinejoin="round" />
                {issues.map((p) => (
                    <circle key={p.measured_at} cx={x(Date.parse(p.measured_at))} cy={y(p.value)} r="3" fill="#ef4444">
                        <title>{`${p.measured_at}: ${p.flags.join(', ')}`}</title>
                    </circle>
                ))}
                <text x={PAD.l - 4} y={PAD.t + 8} textAnchor="end" fontSize="9" fill="currentColor" opacity="0.6">{hi.toFixed(0)}</text>
                <text x={PAD.l - 4} y={H - PAD.b} textAnchor="end" fontSize="9" fill="currentColor" opacity="0.6">{lo.toFixed(0)}</text>
                <text x={W - PAD.r} y={H - 3} textAnchor="end" fontSize="9" fill="currentColor" opacity="0.6">
                    last {seconds}s · {points.length} samples
                </text>
            </>
        );
    }

    return (
        <div className="rounded-xl border border-[var(--muted)] p-3">
            <div className="flex items-baseline justify-between mb-1">
                <span className="text-sm font-semibold">{spec.label}</span>
                <span className="font-mono text-lg" style={{ color }}>
                    {latest ? `${latest.value.toFixed(spec.digits)} ${spec.unit}` : '—'}
                </span>
            </div>
            <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto">{body}</svg>
        </div>
    );
}
