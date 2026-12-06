import axios from 'axios';

export const MISSIONS_API_URL = (import.meta.env.VITE_MISSIONS_API_URL ?? '').replace(/\/$/, '');

const client = axios.create({ baseURL: MISSIONS_API_URL, timeout: 15000 });

export const missionsService = {
    isConfigured: () => Boolean(MISSIONS_API_URL),

    async getSensors({ signal } = {}) {
        const { data } = await client.get('/sensors', { signal });
        return data;
    },

    async getHistory(sensorId, { from, to, limit = 300, source = 'rds', signal } = {}) {
        const { data } = await client.get(`/sensors/${encodeURIComponent(sensorId)}/history`, {
            params: { from, to, limit, source },
            signal,
        });
        return data;
    },
};
