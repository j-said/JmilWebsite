import { useEffect, useRef, useState } from 'react';

export function usePolling(load, intervalMs, deps = []) {
    const [state, setState] = useState({ data: null, error: null, loading: true, updatedAt: null });
    const loadRef = useRef(load);
    loadRef.current = load;

    useEffect(() => {
        let timer;
        let controller;
        let stopped = false;

        const tick = async () => {
            if (stopped) return;
            if (document.hidden) {
                timer = setTimeout(tick, intervalMs);
                return;
            }
            controller = new AbortController();
            try {
                const data = await loadRef.current(controller.signal);
                if (!stopped) setState({ data, error: null, loading: false, updatedAt: Date.now() });
            } catch (error) {
                if (!stopped && error?.name !== 'CanceledError') {
                    setState((s) => ({ ...s, error, loading: false }));
                }
            }
            if (!stopped) timer = setTimeout(tick, intervalMs);
        };

        setState((s) => ({ ...s, loading: true }));
        tick();
        return () => {
            stopped = true;
            clearTimeout(timer);
            controller?.abort();
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [intervalMs, ...deps]);

    return state;
}
