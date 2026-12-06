import { useMemo } from 'react';
import { isOnline } from './telemetry';

const W = 640;
const H = 400;
const PAD = 36;

export default function FleetMap({ drones, trail, selectedId, onSelect, now }) {
    const view = useMemo(() => {
        const points = [
            ...drones.filter((d) => d.location?.lat != null).map((d) => d.location),
            ...(trail ?? []),
        ];
        if (!points.length) return null;
        const lat0 = points.reduce((s, p) => s + p.lat, 0) / points.length;
        const kx = 111_320 * Math.cos((lat0 * Math.PI) / 180);
        const ky = 110_540;
        const xs = points.map((p) => p.lon * kx);
        const ys = points.map((p) => p.lat * ky);
        const [minX, maxX, minY, maxY] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
        const span = Math.max(maxX - minX, (maxY - minY) * (W / H), 200);
        const scale = (W - 2 * PAD) / span;
        const cx = (minX + maxX) / 2;
        const cy = (minY + maxY) / 2;
        const project = (p) => [W / 2 + (p.lon * kx - cx) * scale, H / 2 - (p.lat * ky - cy) * scale];
        const gridM = [50, 100, 200, 500, 1000, 2000].find((g) => g * scale > 60) ?? 5000;
        return { project, scale, gridM };
    }, [drones, trail]);

    if (!view) {
        return (
            <div className="aspect-[16/10] rounded-2xl border border-[var(--muted)] flex items-center justify-center text-sm opacity-60">
                No positions yet — start the emulator.
            </div>
        );
    }

    const { project, scale, gridM } = view;
    const step = gridM * scale;
    const selected = drones.find((d) => d.id === selectedId);
    const trailPath = (trail ?? []).map((p) => project(p).map((v) => v.toFixed(1)).join(',')).join(' ');

    return (
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full rounded-2xl border border-[var(--muted)] bg-[#0f1a12] select-none" role="img" aria-label="Fleet map">
            <defs>
                <pattern id="grid" width={step} height={step} patternUnits="userSpaceOnUse" x={W / 2} y={H / 2}>
                    <path d={`M ${step} 0 L 0 0 0 ${step}`} fill="none" stroke="#2f4a35" strokeWidth="1" />
                </pattern>
            </defs>
            <rect width={W} height={H} fill="url(#grid)" />

            {selected && trailPath && (
                <polyline points={trailPath} fill="none" stroke={selected.color} strokeOpacity="0.75" strokeWidth="2" strokeLinejoin="round" />
            )}

            {drones.map((d) => {
                if (d.location?.lat == null) return null;
                const [x, y] = project(d.location);
                const online = isOnline(d, now);
                const active = d.id === selectedId;
                return (
                    <g key={d.id} transform={`translate(${x},${y})`} onClick={() => onSelect(d.id)} className="cursor-pointer">
                        {online && <circle r="14" fill={d.color} opacity="0.18" className="animate-ping" style={{ transformOrigin: 'center', transformBox: 'fill-box' }} />}
                        <circle r={active ? 9 : 7} fill={online ? d.color : '#6b7280'} stroke={active ? '#fff' : '#0f1a12'} strokeWidth="2" />
                        <text x="12" y="-10" fill={online ? d.color : '#9ca3af'} fontSize="13" fontWeight="700" fontFamily="ui-monospace, monospace">
                            {d.id.toUpperCase()}
                        </text>
                        <text x="12" y="5" fill="#d1d5db" fontSize="11" fontFamily="ui-monospace, monospace">
                            {d.sensors.altitude ? `${d.sensors.altitude.value.toFixed(0)} m` : ''}
                        </text>
                    </g>
                );
            })}

            <g transform={`translate(${PAD},${H - 18})`} fontFamily="ui-monospace, monospace" fontSize="11" fill="#d1d5db">
                <line x1="0" x2={step} y1="0" y2="0" stroke="#d1d5db" strokeWidth="2" />
                <text x={step + 8} y="4">{gridM >= 1000 ? `${gridM / 1000} km` : `${gridM} m`}</text>
            </g>
            <text x={W - 16} y="24" textAnchor="end" fill="#d1d5db" fontSize="14" fontWeight="700" fontFamily="ui-monospace, monospace">N ↑</text>
        </svg>
    );
}
