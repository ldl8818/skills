// Interaction counts of X posts. A count X did not send stays null, never 0.
export const X_METRICS = ['likes', 'retweets', 'replies', 'quotes', 'bookmarks', 'views', 'shares'];

const count = value => {
    if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+$/.test(value))) return null;
    const number = Number(value);
    return Number.isSafeInteger(number) && number >= 0 ? number : null;
};

export function extractTwitterMetrics(tweet) {
    const legacy = tweet?.legacy ?? {};
    return {
        likes: count(legacy.favorite_count),
        retweets: count(legacy.retweet_count),
        replies: count(legacy.reply_count),
        quotes: count(legacy.quote_count),
        bookmarks: count(legacy.bookmark_count),
        views: count(tweet?.views?.count),
        // X does not expose a separate total for the share-menu action.
        shares: null,
    };
}

/** Remember the counts of every post in a response, by post ID. */
export function collectPosts(payload, posts) {
    const add = (id, tweet) => {
        const known = posts.get(id), next = extractTwitterMetrics(tweet);
        if (known) for (const name of X_METRICS) next[name] ??= known[name];
        posts.set(id, next);
    };
    const stack = [payload];
    while (stack.length) {
        const node = stack.pop();
        if (!node || typeof node !== 'object') continue;
        if (Array.isArray(node.entries)) {
            // X mixes a "were these results relevant?" card into results; stock rejects the page over it.
            node.entries = node.entries.filter(entry => !String(entry?.entryId).startsWith('relevanceprompt-'));
        }
        if (typeof node.rest_id === 'string' && (/^Tweet/.test(node.__typename) || (node.legacy
            && ('favorite_count' in node.legacy || 'full_text' in node.legacy)))) add(node.rest_id, node);
        // The notification feed keeps posts in a plain ID map.
        if (node.globalObjects?.tweets) {
            for (const [id, legacy] of Object.entries(node.globalObjects.tweets)) add(id, { legacy });
        }
        stack.push(...Object.values(node));
    }
}
