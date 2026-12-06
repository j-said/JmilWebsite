import { useState } from 'react';
import { formatAge } from './telemetry';

export default function CameraFeed({ camera, now }) {
    const [failedUrl, setFailedUrl] = useState(null);
    const url = camera?.image_url;

    return (
        <div className="rounded-xl border border-[var(--muted)] overflow-hidden">
            <div className="flex items-center justify-between px-3 py-2 text-sm">
                <span className="font-semibold">Camera</span>
                <span className="opacity-60 text-xs">{camera ? formatAge(now - Date.parse(camera.measured_at)) : 'no snapshots'}</span>
            </div>
            <div className="aspect-[3/2] bg-black/80 flex items-center justify-center">
                {url && failedUrl !== url ? (
                    <img src={url} alt={`Snapshot ${camera.object_key}`} className="w-full h-full object-cover" onError={() => setFailedUrl(url)} />
                ) : (
                    <span className="text-xs text-white/50 px-4 text-center">
                        {url ? 'Snapshot link expired, waiting for the next refresh' : 'Waiting for the first snapshot'}
                    </span>
                )}
            </div>
            {camera?.flags?.length > 0 && <div className="px-3 py-2 text-xs text-red-500">{camera.flags.join(', ')}</div>}
        </div>
    );
}
