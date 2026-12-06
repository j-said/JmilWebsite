export const DRONE_COLORS = ['#FFA500', '#38BDF8', '#A3E635', '#F472B6', '#FFD700', '#C084FC', '#2DD4BF', '#FB7185', '#94A3B8'];

export const SENSORS = {
    altitude: { label: 'Altitude', unit: 'm', digits: 1, limit: 120, limitLabel: '120 m ceiling' },
    battery: { label: 'Battery', unit: 'V', digits: 2, limit: 14, limitLabel: 'low 14.0 V', limitBelow: true },
    airspeed: { label: 'Airspeed', unit: 'm/s', digits: 1, limit: 25, limitLabel: 'max 25 m/s' },
};

export const FLAG_LABELS = {
    above_ceiling: 'Above 120 m',
    altitude_jump: 'Altitude jump',
    battery_low: 'Battery low',
    battery_critical: 'Battery critical',
    overspeed: 'Overspeed',
    airspeed_spike: 'Airspeed spike',
    gps_mismatch: 'GPS mismatch',
    out_of_range: 'Out of range',
    image_missing: 'Image missing',
    image_too_large: 'Image too large',
};

export const ONLINE_MS = 10_000;

export function groupByDrone(rows = []) {
    const drones = new Map();
    for (const row of rows) {
        if (!drones.has(row.drone_id)) drones.set(row.drone_id, { id: row.drone_id, sensors: {}, lastSeen: 0, location: null });
        const drone = drones.get(row.drone_id);
        drone.sensors[row.sensor_type] = row;
        const t = Date.parse(row.measured_at);
        if (t > drone.lastSeen && row.sensor_type !== 'camera') {
            drone.lastSeen = t;
            drone.location = row.location;
        }
    }
    return [...drones.values()]
        .sort((a, b) => a.id.localeCompare(b.id))
        .map((d, i) => ({ ...d, color: DRONE_COLORS[i % DRONE_COLORS.length] }));
}

export function isOnline(drone, now = Date.now()) {
    return now - drone.lastSeen < ONLINE_MS;
}

export function formatAge(ms) {
    if (!Number.isFinite(ms)) return '—';
    if (ms < 2000) return 'now';
    const s = Math.round(ms / 1000);
    if (s < 60) return `${s}s ago`;
    const m = Math.round(s / 60);
    return m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`;
}

export function formatValue(sensorType, value) {
    const spec = SENSORS[sensorType];
    if (value == null || !spec) return '—';
    return `${Number(value).toFixed(spec.digits)} ${spec.unit}`;
}

export const STATUS_STYLES = {
    ok: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/40',
    warning: 'bg-amber-500/15 text-amber-500 border-amber-500/40',
    anomaly: 'bg-red-500/15 text-red-500 border-red-500/40',
};
