/* Shared by the unified DocMind page (AI 问答 + 代码工作台).
 *
 * 会话按「产品域」隔离，而不是按 URL 路径：
 *   · 问答域 ask-*：window.DocMindSession（沿用 docmind_session_id:ask / docmind-session:ask:）
 *   · 工作台域 web-*：window.DocMindWbSession（沿用旧键 docmind_session_id / docmind-session:，
 *     已有工作台历史会话无缝保留）
 *
 * 2026-12 两页融合后两个域在同一个文档里同时存在，因此各持一份独立的
 * session id / Web Lock / 串行队列。问答域照旧在页面加载时领取；工作台域
 * 等第一次进入「代码工作台」时才 start()，避免仅打开问答页就抢占工作台
 * 会话锁（另开 /workbench 标签页仍能续上原会话）。
 */
(() => {
  const locks = navigator.locks;
  const hasLocks = !!locks?.request;

  function createScope(scope) {
    const isWb = scope === 'wb';
    const key = isWb ? 'docmind_session_id' : 'docmind_session_id:ask';
    const lockPrefix = isWb ? 'docmind-session:' : 'docmind-session:ask:';
    let id = '', release = null, hidden = false, started = false;
    let serial = Promise.resolve();
    let resolveReady, rejectReady;
    const ready = new Promise((resolve, reject) => { resolveReady = resolve; rejectReady = reject; });
    // 调用方尚未接上 ready 时（例如仅打开问答页，工作台域永不 start）不能留下未处理拒绝。
    ready.catch(() => {});

    function randomHex() {
      try {
        const c = globalThis.crypto;
        if (c && typeof c.randomUUID === 'function') return c.randomUUID().replace(/-/g, '');
      } catch { /* fall through */ }
      return Math.random().toString(16).slice(2) + Math.random().toString(16).slice(2);
    }
    const fresh = () => (isWb ? 'web-' : 'ask-') +
      (randomHex().replace(/[^0-9a-fA-F]/g, '') + '0'.repeat(24)).slice(0, 24);
    function save(value) {
      const changed = id !== value;
      id = value;
      try { sessionStorage.setItem(key, value); } catch { /* memory only */ }
      // 会话 id 是命令式客户端内部状态；通知同一文档里的 Vue 页面同步标题/花名册/洞察，
      // 否则切会话后 computed(currentSessionItem) 会停在上一篇的缓存值。
      if (changed) {
        try {
          window.dispatchEvent(new CustomEvent('docmind:sessionchange', { detail: { scope, id: value } }));
        } catch { /* 老浏览器忽略自定义事件失败 */ }
      }
    }
    function claim(value) {
      return new Promise((resolve, reject) => {
        locks.request(lockPrefix + value, { ifAvailable: true }, lock => {
          if (!lock || hidden) { resolve(null); return; }
          return new Promise(done => { resolve(done); });
        }).catch(reject);
      });
    }
    async function acquire(value, rotate) {
      if (!hasLocks) {
        // Without an atomic browser lock, allocate a new document session. Never
        // silently adopt a copied id based on a throttled heartbeat or TTL.
        if (!rotate) return false;
        save(fresh());
        return true;
      }
      let candidate = value || fresh();
      let unlock = await claim(candidate);
      if (!unlock && rotate && !hidden) { candidate = fresh(); unlock = await claim(candidate); }
      if (!unlock) return false;
      const oldRelease = release;
      release = unlock;
      save(candidate);
      oldRelease?.();
      return true;
    }
    let saved = '';
    try { saved = sessionStorage.getItem(key) || ''; } catch { /* memory only */ }

    /** 领取本域会话 id；可重复调用，始终返回同一个 ready Promise。 */
    function start() {
      if (!started) {
        started = true;
        (async () => {
          try {
            const ok = await acquire(saved, true);
            if (!ok) throw new Error('无法取得独立会话，请刷新页面重试。');
            resolveReady(id);
          } catch (e) {
            rejectReady(e);
          }
        })();
      }
      return ready;
    }
    function set(value) {
      const candidate = String(value || '').trim();
      const next = start().then(async () => {
        if (!candidate || hidden) return false;
        if (candidate === id) return true;
        return acquire(candidate, false);
      });
      serial = next.catch(() => {});
      return next;
    }
    function create() {
      const next = start().then(async () => await acquire(fresh(), true) ? id : '');
      serial = next.catch(() => {});
      return next;
    }
    window.addEventListener('pagehide', () => { hidden = true; release?.(); release = null; });
    return { scope, ready, start, get() { return id; }, set, create };
  }

  const ask = createScope('ask');
  const wb = createScope('wb');
  // 问答域：保持原有语义，加载即领取。
  window.DocMindSession = ask;
  // 工作台域：首次进入代码工作台时由 WorkbenchPane 调用 start()。
  window.DocMindWbSession = wb;
  void ask.start().catch(() => {});
  // A BFCache document has released its claims; reload before accepting input.
  window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
})();
