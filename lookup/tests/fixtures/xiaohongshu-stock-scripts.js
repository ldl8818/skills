// Verbatim passages of @jackwener/opencli (Apache-2.0) xiaohongshu/search.js and comments.js that lookup's
// adapters adjust. scripts/adapters-check.mjs compares the adapters with the installed release itself.
const FILTER_SETTLE_SECONDS = 8;

export function matchesSearch(location, webHost, query) {
    if (location.origin !== 'https://' + webHost) return false;
    const ai = location.pathname === '/search_result_ai';
    if (!ai && location.pathname !== '/search_result') return false;
    const values = new URLSearchParams(location.search).getAll('keyword');
    if (values.length !== 1) return false;
    if (values[0] === query) return true;
    // The AI search route can encode the keyword twice.
    try { return ai && decodeURIComponent(values[0]) === query; } catch { return false; }
}

export function buildApplySearchFiltersJs(requestedFilters, webHost, query) {
    return `
      (async () => {
        const requestedFilters = ${JSON.stringify(requestedFilters)};
        const current = () => (${matchesSearch.toString()})(window.location, ${JSON.stringify(webHost)}, ${JSON.stringify(query)});
        const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
        const text = (element) => (element?.textContent || '').replace(/\\s+/g, '').trim();
        const visible = (element) => {
          if (!element || element.closest('[aria-hidden="true"], [hidden], [inert]')) return false;
          const rect = element.getBoundingClientRect();
          if (rect.width <= 0 || rect.height <= 0) return false;
          // A measurable box can still be a transparent instrumentation clone.
          // Check ancestors too; retain the unique-match guard for real controls.
          for (let node = element; node; node = node.parentElement) {
            const style = getComputedStyle(node);
            if (style.display === 'none' || style.visibility === 'hidden' ||
                (style.opacity !== '' && Number(style.opacity) < 0.01)) return false;
          }
          return true;
        };
        const visibleMatches = (root, selector) =>
          Array.from(root.querySelectorAll(selector)).filter(visible);
        const authBlocked = () => /登录后查看搜索结果/.test(document.body?.innerText || '') ||
          visible(document.querySelector('#login-btn'));
        const locationBlocked = () => /请开启浏览器地理位置权限/.test(document.body?.innerText || '');
        const panels = () => visibleMatches(document, '.search-layout__top > .filter > .filter-panel, .filter.ai-chat-filter > .filter-panel');
        const triggers = () => visibleMatches(document, '.search-layout__top > .filter, .filter.ai-chat-filter');

        const openPanel = async () => {
          let clicked = false;
          for (let attempt = 0; attempt < 16; attempt++) {
            if (authBlocked()) return { status: 'auth', detail: 'login_wall' };
            if (!current()) return { status: 'changed' };
            const currentPanels = panels();
            if (currentPanels.length === 1) return { status: 'ok', panel: currentPanels[0] };
            if (currentPanels.length > 1) return { status: 'layout', detail: 'ambiguous_filter_panel' };
            const currentTriggers = triggers();
            if (currentTriggers.length > 1) return { status: 'layout', detail: 'ambiguous_filter_trigger' };
            if (!clicked && currentTriggers.length === 1) {
              const trigger = currentTriggers[0];
              const labels = visibleMatches(trigger, ':scope > span').filter(el => /^(?:筛选|篩選|filters?)$/i.test(text(el)));
              const targets = labels.length ? labels : visibleMatches(trigger, ':scope > .filter-icon');
              if (targets.length !== 1) return { status: 'layout', detail: 'filter_trigger_target_not_found' };
              targets[0].click();
              clicked = true;
            }
            await sleep(100);
          }
          return { status: 'layout', detail: 'filter_panel_not_found' };
        };

        const findOption = (panel, request) => {
          const groups = visibleMatches(panel, '.filters').filter((group) => {
            const label = Array.from(group.children).find((child) => child.tagName === 'SPAN');
            return request.group.includes(text(label).toLowerCase());
          });
          if (groups.length !== 1) {
            return { status: 'layout', detail: groups.length ? 'ambiguous_group' : 'group_not_found' };
          }
          const options = visibleMatches(groups[0], '.tag-container > .tags')
            .filter((option) => request.option.includes(text(option).toLowerCase()));
          if (options.length !== 1) {
            return { status: 'layout', detail: options.length ? 'ambiguous_option' : 'option_not_found' };
          }
          return { status: 'ok', option: options[0] };
        };
        const isActive = (option) => option.classList.contains('active');
        const ready = () => visibleMatches(document, 'section.note-item, section:has(a[href*="/search_result/"]), section:has(a[href*="/explore/"]), .search-empty-wrapper').length > 0;
        const busy = () => visibleMatches(
          document,
          '.search-layout__main [aria-busy="true"], .search-layout__main [class*="skeleton"], .search-layout__main [class*="loading"]',
        ).length > 0;
        const snapshot = () => {
          const rows = visibleMatches(document, 'section.note-item, section:has(a[href*="/search_result/"]), section:has(a[href*="/explore/"])')
            .map((row) => {
              const anchor = row.querySelector('a[href*="/search_result/"], a[href*="/explore/"]');
              return [anchor?.getAttribute('href') || '', text(row)];
            });
          const feed = document.querySelector('.feeds-container');
          return JSON.stringify([
            rows,
            visibleMatches(document, '.search-empty-wrapper').length,
            document.documentElement?.scrollHeight || 0,
            feed ? feed.clientHeight : null,
          ]);
        };

        for (const request of requestedFilters) {
          const opened = await openPanel();
          if (opened.status !== 'ok') return opened;
          let found = findOption(opened.panel, request);
          if (found.status !== 'ok') {
            if (request.capability === 'location') return { status: 'location', detail: found.detail };
            if (request.capability === 'account') return { status: 'capability', detail: found.detail };
            return found;
          }
          if (isActive(found.option)) {
            continue;
          }

          const clickedAt = Date.now();
          if (!current()) return { status: 'changed' };
          found.option.click();
          // The AI layout can dismiss the panel on selection. Reopen it
          // once to read back state, without ever replaying the chip click.
          let reopened = false;
          let becameActive = false;
          while (Date.now() - clickedAt < 2500) {
            if (authBlocked()) return { status: 'auth', detail: 'login_wall' };
            if (!current()) return { status: 'changed' };
            if (locationBlocked()) return { status: 'location', detail: 'geolocation_denied' };
            const currentPanels = panels();
            if (currentPanels.length > 1) return { status: 'layout', detail: 'ambiguous_filter_panel' };
            let panel = currentPanels[0];
            if (!panel && !reopened && Date.now() - clickedAt >= 300) {
              reopened = true;
              const opened = await openPanel();
              if (opened.status !== 'ok') return opened;
              panel = opened.panel;
            }
            if (panel) {
              found = findOption(panel, request);
              if (found.status === 'ok' && isActive(found.option)) {
                becameActive = true;
                break;
              }
            }
            await sleep(100);
          }
          if (!becameActive) {
            if (request.capability === 'location') return { status: 'location', detail: 'chip_not_active' };
            if (request.capability === 'account') return { status: 'capability', detail: 'chip_not_active' };
            return { status: 'inactive', detail: request.group[0] + '/' + request.option[0] };
          }

          let stableSamples = 0;
          let previousSnapshot = '';
          while (Date.now() - clickedAt < ${FILTER_SETTLE_SECONDS * 1000}) {
            const currentSnapshot = snapshot();
            if (Date.now() - clickedAt >= 1500 && ready() && !busy()) {
              stableSamples = currentSnapshot === previousSnapshot ? stableSamples + 1 : 1;
              previousSnapshot = currentSnapshot;
              if (stableSamples >= 3) break;
            }
            else {
              stableSamples = 0;
              previousSnapshot = '';
            }
            await sleep(200);
          }
          if (stableSamples < 3) {
            return { status: 'timeout', detail: request.group[0] + '/' + request.option[0] };
          }
        }
        // A later selection can reset an earlier one. Read back the entire
        // vector once the last change has settled, without repeating a click.
        const finalPanel = await openPanel();
        if (finalPanel.status !== 'ok') return finalPanel;
        for (const request of requestedFilters) {
          const found = findOption(finalPanel.panel, request);
          if (found.status !== 'ok' || !isActive(found.option)) {
            return { status: 'inactive', detail: request.group[0] + '/' + request.option[0] };
          }
        }
        return { status: 'ok' };
      })()
    `;
}

export function parseXhsLikeCountText(value) {
    const integerRe = /^(?:\d+|\d{1,3}(?:[,，]\d{3})+)\+?$/u;
    const shortformRe = /^((?:\d+|\d{1,3}(?:[,，]\d{3})+)(?:\.\d+)?)([wWkK万千])\+?$/u;
    const raw = String(value ?? '').replace(/\s+/g, '');
    if (!raw)
        return 0;
    if (integerRe.test(raw))
        return Number(raw.replace(/[,+，]/g, ''));
    const short = raw.match(shortformRe);
    if (!short)
        return 0;
    const numeric = Number(short[1].replace(/[,，]/g, ''));
    if (!Number.isFinite(numeric))
        return 0;
    const unit = short[2].toLowerCase();
    const multiplier = unit === 'w' || unit === '万' ? 10000 : 1000;
    return Math.round(numeric * multiplier);
}
