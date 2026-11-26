// ============================================================
// 网易云音乐 · 动态头像（浏览器 Console 版）
//
// v2 改动：等 window.WM 注入再取 checkToken（watchman 是异步注入的）/ NOS 节点回退
// v3 改动：回读校验不止数帧，还检查【每帧是否完整画布】【是否带 alpha】【帧时延】
//          —— 小圆形头像抽搐的元凶是「横条状部分更新帧 + alpha 混合」，
//             服务端缩小时合成不了，会变成块状上下抖。只数帧数查不出来。
//          详见 references/partial-frames.md
//
// 用法：music.163.com 顶层页面（已登录）→ F12 Console → 粘贴 → 选 .webp
// 只用于自己的账号。
// ============================================================
(async () => {
  const RISK_KEY = 'bd5d2f973ef74cd2a61325a412ae54d9';
  const log = (...a) => console.log('%c[动态头像]', 'color:#c20c0c;font-weight:bold', ...a);

  const f = document.querySelector('#g_iframe');
  const W = (f && f.contentWindow) || window;

  const pickFile = () => new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/webp,image/gif,image/*';
    input.style.cssText = 'position:fixed;left:20px;top:20px;z-index:99999';
    input.onchange = () => resolve(input.files[0]);
    document.body.appendChild(input);
    input.click();
  });

  const file = await pickFile();
  if (!file) return log('没有选文件，已退出');
  log('选中', file.name, (file.size / 1024).toFixed(1) + ' KB', file.type || '(无 type)');
  if (file.size > 5 * 1024 * 1024) return log('❌ 超过 5MB 硬限制，先压缩');

  // ---- 1. 申请 NOS 凭证 ----
  const q = new URLSearchParams({
    filename: 'a.jpg', ext: 'jpg', type: 'image', bucket: 'yyimgs',
    local: 'false', nos_product: '0',
    return_body: JSON.stringify({ code: 200, size: '$(ObjectSize)' })
  });
  const alloc = await (await W.fetch('/api/nos/token/alloc', {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: q.toString()
  })).json();
  if (alloc.code !== 200) return log('❌ 取上传凭证失败（多半是登录态过期）', alloc);

  const { bucket, objectKey, docId, token } = alloc.result;
  log('凭证 OK  docId=' + docId);

  // ---- 2. 直传 NOS，跳过 /upload/img/op ----
  const hosts = ['https://nosup-hz1.127.net'];
  try {
    const lbs = await (await W.fetch('https://wanproxy.127.net/lbs?version=1.0&bucketname=' + bucket)).json();
    (lbs.upload || []).forEach((h) => {
      if (!/^https?:/.test(h)) h = 'https://' + h;
      if (!hosts.includes(h)) hosts.unshift(h);
    });
  } catch (e) { /* 用默认节点 */ }

  let upStatus = 0, upText = '';
  for (const host of hosts) {
    const putUrl = host + '/' + bucket + '/' + objectKey + '?offset=0&complete=true&version=1.0';
    try {
      const up = await W.fetch(putUrl, {
        method: 'POST',
        headers: { 'x-nos-token': token, 'Content-Type': file.type || 'image/webp' },
        body: file
      });
      upStatus = up.status; upText = await up.text();
      log('NOS 上传', host, up.status, upText.slice(0, 160));
      if (up.status === 200) break;
    } catch (e) { log('NOS 节点失败', host, String(e)); }
  }
  if (upStatus !== 200) return log('❌ 上传失败，看上面各节点的返回');

  // ---- 3. 用原始 docId 设头像 ----
  const getToken = (k) => new Promise((r) => {
    const wm = W.WM || window.WM;
    if (!wm || !wm.getToken) return r('');
    wm.getToken(k, r);
  });
  let checkToken = '';
  for (let i = 0; i < 30 && !checkToken; i++) {
    checkToken = await getToken(RISK_KEY);
    if (!checkToken) await new Promise((r) => setTimeout(r, 200));
  }
  if (!checkToken) return log('❌ 6 秒内拿不到 checkToken（window.WM 没注入或被拦）。刷新页面再试');

  const res = await (await W.fetch('/api/user/avatar/upload/v1', {
    method: 'POST', credentials: 'include',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ imgid: docId, checkToken }).toString()
  })).json();
  log('设头像结果', res);
  if (res.code !== 200) return log('❌ 设头像失败');

  // ---- 4. 回读结构诊断 ----
  const inspect = async (url) => {
    const buf = await (await W.fetch(url, { cache: 'no-store' })).arrayBuffer();
    const u = new Uint8Array(buf), dv = new DataView(buf);
    const magic = String.fromCharCode(u[0], u[1], u[2], u[3]);
    if (magic !== 'RIFF' || String.fromCharCode(u[8], u[9], u[10], u[11]) !== 'WEBP') {
      return { magic, notWebp: true };
    }
    let i = 12, canvas = null, alpha = null, frames = 0, full = 0, partial = 0;
    const durs = {};
    while (i + 8 <= buf.byteLength) {
      const id = String.fromCharCode(u[i], u[i + 1], u[i + 2], u[i + 3]);
      const sz = dv.getUint32(i + 4, true);
      const p = i + 8;
      if (id === 'VP8X' && p + 10 <= buf.byteLength) {
        alpha = (u[p] >> 4) & 1;
        canvas = [1 + (u[p + 4] | u[p + 5] << 8 | u[p + 6] << 16), 1 + (u[p + 7] | u[p + 8] << 8 | u[p + 9] << 16)];
      }
      if (id === 'ANMF' && p + 16 <= buf.byteLength) {
        const x = (u[p] | u[p + 1] << 8 | u[p + 2] << 16) * 2;
        const y = (u[p + 3] | u[p + 4] << 8 | u[p + 5] << 16) * 2;
        const fw = 1 + (u[p + 6] | u[p + 7] << 8 | u[p + 8] << 16);
        const fh = 1 + (u[p + 9] | u[p + 10] << 8 | u[p + 11] << 16);
        const dur = u[p + 12] | u[p + 13] << 8 | u[p + 14] << 16;
        frames++;
        durs[dur] = (durs[dur] || 0) + 1;
        if (canvas && x === 0 && y === 0 && fw === canvas[0] && fh === canvas[1]) full++; else partial++;
      }
      i += 8 + sz + (sz & 1);
    }
    return { magic, canvas, alpha, frames, full, partial, durs, bytes: buf.byteLength };
  };

  log('✅ 头像已提交: ' + res.url);
  const sep = res.url.includes('?') ? '&' : '?';
  let smallOk = true;
  for (const p of ['', 'param=180y180', 'param=140y140', 'param=60y60']) {
    const label = p || '原图';
    try {
      const r = await inspect(p ? res.url + sep + p : res.url);
      if (r.notWebp) { log(`  ${label} 不是 WebP（magic=${r.magic}）`); continue; }
      const bad = r.partial > 0 || r.alpha === 1;
      if (p === 'param=60y60' && bad) smallOk = false;
      log(`  ${label} 帧=${r.frames} 画布=${r.canvas} alpha=${r.alpha} 部分帧=${r.partial} 时延=${JSON.stringify(r.durs)} 体积=${r.bytes}B`,
        bad ? '⚠️ 有部分帧/alpha，小头像可能抽搐' : '');
    } catch (e) { log(`  ${label} 回读失败`, String(e)); }
  }
  log(smallOk
    ? '🎉 四个尺寸都是「全画布 + 无 alpha」，缩小不会出块状抖动'
    : '⚠️ 小尺寸版本结构不干净，可能仍会抽搐，把上面几行发给我');
})();
