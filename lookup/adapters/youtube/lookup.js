// lookup additions to stock YouTube commands. Registered through cli() by extend().
import { extend, unwrap } from '../_lookup/layer.js';

/**
 * Reads the watch page's own transcript panel. It needs no playback, so it works
 * in a background window where the browser blocks autoplay and the player never
 * requests captions. The panel follows the request's interface language and only
 * has start times; a segment ends where the next one starts.
 */
function buildTranscriptPanelScript(videoId, lang) {
    return `
      (async () => {
        const targetVideoId = ${JSON.stringify(videoId)};
        const langPref = ${JSON.stringify(lang || '')};
        const PANEL_ID = 'PAmodern_transcript_view';
        const player = document.getElementById('movie_player')?.getPlayerResponse?.();
        if (player?.videoDetails?.videoId !== targetVideoId) return null;
        const tracks = player.captions?.playerCaptionsTracklistRenderer?.captionTracks;
        if (!Array.isArray(tracks) || !tracks.length) return null;

        const track = langPref
          ? tracks.find(t => t.languageCode === langPref) || tracks.find(t => t.languageCode?.startsWith(langPref))
          : tracks.find(t => t.languageCode === 'en') || tracks.find(t => t.kind !== 'asr') || tracks[0];
        if (!track) {
          return { error: 'No "' + langPref + '" captions for this video. Available: ' + [...new Set(tracks.map(t => t.languageCode))].join(', ') };
        }

        function visit(node, fn, depth = 0) {
          if (!node || typeof node !== 'object' || depth > 80) return;
          fn(node);
          for (const child of Object.values(node)) visit(child, fn, depth + 1);
        }
        let params = '';
        visit(window.ytInitialData, (node) => {
          const tag = node.contentSourcePanelIdentifier?.tag || node.identifier?.tag;
          if (!params && tag === PANEL_ID) params = node.globalConfiguration?.params || '';
        });
        try {
          const raw = atob(decodeURIComponent(params).replace(/-/g, '+').replace(/_/g, '/'));
          if (!raw.includes(targetVideoId)) return null;
        } catch {
          return null;
        }

        const context = JSON.parse(JSON.stringify(window.ytcfg?.get?.('INNERTUBE_CONTEXT') || null));
        if (!context?.client) return null;
        context.client.hl = track.languageCode;
        const resp = await fetch('/youtubei/v1/get_panel?prettyPrint=false', {
          method: 'POST',
          credentials: 'include',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ context, panelId: PANEL_ID, params }),
        });
        // 400 is how YouTube rejects a caption language that is not an interface language.
        if (!resp.ok) return { error: 'Transcript panel returned HTTP ' + resp.status + ' for captions "' + track.languageCode + '"' };

        const rows = [];
        visit(await resp.json(), (node) => {
          const item = node.macroMarkersPanelItemViewModel;
          const parts = item?.item?.timelineItemViewModel?.contentItems;
          const start = item?.onTap?.innertubeCommand?.watchEndpoint?.startTimeSeconds;
          if (!Array.isArray(parts) || typeof start !== 'number') return;
          const text = parts.map(part => part?.transcriptSegmentViewModel?.simpleText || '').join(' ').replace(/\\s+/g, ' ').trim();
          if (text) rows.push({ start, end: start, text });
        });
        if (!rows.length) return null;
        const total = Number(player.videoDetails.lengthSeconds) || 0;
        rows.forEach((row, i) => { row.end = Math.max(row.start, i + 1 < rows.length ? rows[i + 1].start : total); });

        const base = track.languageCode.split('-')[0];
        const variants = [...new Set(tracks.map(t => t.languageCode).filter(code => code.split('-')[0] === base))];
        return { rows, language: track.languageCode, variants };
      })()
    `;
}

extend('youtube/transcript', {
    scripts: [{
        // The player script returns null when the player never requested captions.
        when: code => code.includes('const targetVideoId = ') && code.includes('playVideo'),
        edit: [[`try { player.playVideo?.(); } catch {}
`, `try { player.playVideo?.(); } catch {}
          // Without a user gesture the browser refuses playback, and an unstarted
          // player never requests captions: skip the wait and read the panel.
          const video = document.querySelector('#movie_player video');
          const autoplayBlocked = await Promise.race([
            Promise.resolve(video?.play?.()).then(() => false, err => err?.name === 'NotAllowedError'),
            sleep(3000).then(() => false),
          ]);
          if (autoplayBlocked && !capturedJson3Text && !findTimedtextUrl(track)) return null;
`]],
        async result(value, ctx, code) {
            if (unwrap(value) != null) return value;
            const id = JSON.parse(code.match(/const targetVideoId = ("[^"]+")/)[1]);
            const panel = unwrap(await ctx.page.evaluate(buildTranscriptPanelScript(id, ctx.kwargs.lang || '')));
            ctx.panelError = typeof panel?.error === 'string' ? panel.error : '';
            if (!Array.isArray(panel?.rows) || !panel.rows.length) return value;
            if (ctx.kwargs.lang && panel.variants?.length > 1) {
                console.error(`Warning: this video has ${panel.variants.join(', ')} captions and the transcript panel cannot pick between them; the text may not be "${panel.language}".`);
            }
            return panel.rows;
        },
    }, {
        // Stock's last source. Its generic "empty response" would hide why the panel failed.
        when: code => code.includes('Caption URL returned empty response'),
        needed: () => false,
        result: (value, ctx) => unwrap(value)?.error === 'Caption URL returned empty response' && ctx.panelError
            ? { error: ctx.panelError } : value,
    }],
});

const session = 'youtube';
extend('youtube/history', { session });
extend('youtube/search', { session });
// Writes: only the token changes hands. What is written, and whether, stays with the stock command.
extend('youtube/comment', { session });
extend('youtube/like', { session });
extend('youtube/subscribe', { session });
extend('youtube/unlike', { session });
extend('youtube/unsubscribe', { session });
