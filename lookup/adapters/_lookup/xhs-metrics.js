// Interaction counts of Xiaohongshu notes. A count absent from the source stays null, never 0.
export const XHS_METRICS = ['likes', 'collects', 'comments', 'shares'];

export function normalizeXhsCount(value, zeroLabels = []) {
    if (value?.__v_isRef === true) value = value.value;
    if (typeof value !== 'string' && typeof value !== 'number') return null;
    if (typeof value === 'number' && (!Number.isSafeInteger(value) || value < 0)) return null;
    const text = String(value).replace(/\s+/g, '').trim();
    if (zeroLabels.includes(text)) return '0';
    if (/^(?:\d+|\d{1,3}(?:[,，]\d{3})+)(?:(?:\.\d+)?[wWkKmM万千亿])?\+?$/.test(text)) {
        return text;
    }
    return null;
}

export function extractXhsMetrics(info = {}) {
    return {
        likes: normalizeXhsCount(info.likedCount ?? info.liked_count),
        collects: normalizeXhsCount(info.collectedCount ?? info.collected_count),
        comments: normalizeXhsCount(info.commentCount ?? info.comment_count),
        shares: normalizeXhsCount(info.shareCount ?? info.share_count),
    };
}

export function readXhsCardCount(card) {
    // The same card control displays saves/replies under those active sorts.
    // Its type is assigned by the verified search filter, never by ".count".
    const specific = card.querySelector('.like-wrapper .count, .like-count');
    const generic = specific ? [] : [...card.querySelectorAll('.count')];
    return normalizeXhsCount((specific || (generic.length === 1 ? generic[0] : null))?.textContent, ['赞', '点赞', '收藏', '评论']);
}

export function readXhsNoteMetrics(noteId, scope, states) {
    const values = { likes: null, collects: null, comments: null, shares: null };
    const sources = {};
    for (const state of states) {
        const entry = state?.noteDetailMap?.[noteId];
        const note = entry?.note;
        // Do not use the first map entry or a recommendation's interaction data.
        if (!noteId || String(note?.noteId ?? note?.note_id ?? '') !== noteId) continue;
        const metrics = extractXhsMetrics(note.interactInfo ?? note.interact_info ?? {});
        for (const key of Object.keys(values)) {
            if (values[key] === null && metrics[key] !== null) {
                values[key] = metrics[key];
                sources[key] = 'note_state';
            }
        }
    }
    const selectors = {
        likes: ['.like-wrapper .count', ['赞', '点赞']],
        collects: ['.collect-wrapper .count', ['收藏']],
        comments: ['.chat-wrapper .count', ['评论']],
        shares: ['.share-wrapper .count', []],
    };
    const bar = scope?.querySelector('.interact-container');
    for (const [key, [selector, labels]] of Object.entries(selectors)) {
        const text = bar?.querySelector(selector)?.textContent;
        const count = normalizeXhsCount(text, labels);
        if (values[key] === null && count !== null) {
            values[key] = count;
            sources[key] = 'note_dom';
        }
    }
    return { ...values, metric_sources: sources };
}

/** Remember the counts of every note entry in a list, under each ID the entry carries. */
export function collectNotes(entries, notes) {
    for (const entry of entries.flat(Infinity)) {
        if (!entry || typeof entry !== 'object') continue;
        const card = entry.noteCard ?? entry.note_card ?? entry;
        const info = card.interactInfo ?? card.interact_info ?? entry.interactInfo ?? entry.interact_info ?? {};
        for (const id of [card.noteId, card.note_id, card.id, entry.noteId, entry.note_id, entry.id]) {
            if (id) notes.set(String(id), extractXhsMetrics(info));
        }
    }
}

/** The same functions as text, for scripts that run inside the page. */
export const XHS_ENGAGEMENT_SOURCE = [
    normalizeXhsCount, extractXhsMetrics, readXhsCardCount, readXhsNoteMetrics,
].map(fn => fn.toString()).join('\n');
