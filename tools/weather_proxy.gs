// 갯벌친구 기상청 날씨 중계 — script.google.com 에서 새 프로젝트로 만들어 웹 앱으로 배포
// 인증키는 코드에 넣지 않는다: 프로젝트 설정 > 스크립트 속성에 KMA_KEY(공공데이터포털 일반 인증키, Decoding 값) 저장.
// 앱이 GET ?p=nx,ny;nx,ny…(&now=1) 로 부르면 기상청 단기예보(3일, 1시간 단위)와, now=1이면 초단기실황(지금)·초단기예보(6시간)를 돌려준다.
// 같은 격자·같은 발표 시각은 캐시(단기 3시간, 초단기 10분)에서 꺼내 기상청 호출을 아낀다(하루 1만 건 한도).
// 돌려주는 값: {g:{"nx,ny":{f:[[유닉스 분, 기온, 풍속, 강수mm, 하늘, 강수형태, 파고], …], n:{t,tp,ws,pr,pty}, u:[[분, 기온, 풍속, 강수, 하늘, 강수형태, 낙뢰], …]}}, b:단기 발표 시각}
// 물때: GET ?t=DT_0001.20270308;DT_0002.20270308… (한 번에 40건까지) → {t:{"DT_0001.20270308":[[유닉스 분, 조위cm], …간조만]}, e:{못 받은 것: 이유}}
//   국립해양조사원 조석예보(고·저조). 인증키는 스크립트 속성 KHOA_KEY가 있으면 그것, 없으면 KMA_KEY를 쓴다. tools/tide.py가 부른다.

const API = 'https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/';
const GRID = /^\d{1,3},\d{1,3}$/;

function out(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
function key() { return PropertiesService.getScriptProperties().getProperty('KMA_KEY'); }
function kst(d) { return new Date(d.getTime() + 9 * 3600e3); } // 한국 시각을 UTC 필드로 읽기
function ymd(d) { return d.toISOString().slice(0, 10).replace(/-/g, ''); }
function hm(d) { return d.toISOString().slice(11, 13) + '00'; }

// 단기예보 발표 시각: 02·05·08·11·14·17·20·23시, 발표 10분 뒤부터 받을 수 있음
function vilBase() {
  const k = kst(new Date(Date.now() - 15 * 60e3));
  let h = k.getUTCHours();
  const hs = [23, 20, 17, 14, 11, 8, 5, 2];
  let b = hs.find(x => x <= h);
  if (b === undefined) { k.setUTCDate(k.getUTCDate() - 1); b = 23; }
  k.setUTCHours(b, 0, 0, 0);
  return k;
}
// 초단기실황: 매시 정각 발표, 40분 뒤부터 / 초단기예보: 매시 30분 발표, 45분 뒤부터
function ncstBase() { const k = kst(new Date(Date.now() - 42 * 60e3)); k.setUTCMinutes(0, 0, 0); return k; }
function ufcBase() { const k = kst(new Date(Date.now() - 47 * 60e3)); k.setUTCMinutes(30, 0, 0); return k; }

function req(op, base, nx, ny, rows) {
  return {
    url: API + op + '?serviceKey=' + encodeURIComponent(key()) + '&pageNo=1&numOfRows=' + rows + '&dataType=JSON&base_date=' + ymd(base) +
      '&base_time=' + (op === 'getUltraSrtFcst' ? base.toISOString().slice(11, 13) + '30' : hm(base)) + '&nx=' + nx + '&ny=' + ny,
    muteHttpExceptions: true
  };
}
function items(res) {
  try {
    if (res.getResponseCode() !== 200) return null;
    const j = JSON.parse(res.getContentText());
    if (j.response.header.resultCode !== '00') return null;
    return j.response.body.items.item;
  } catch (e) { return null; }
}
// 강수량 글자 → mm ('강수없음', '1mm 미만', '1.0mm', '30.0~50.0mm', '50.0mm 이상')
function mm(v) {
  if (v == null) return 0;
  const s = String(v);
  if (/없음/.test(s)) return 0;
  if (/미만/.test(s)) return 0.5;
  const m = s.match(/[\d.]+/g);
  return m ? Number(m[0]) : 0;
}
// 예보 항목을 시각별 한 줄로 묶기
function rows(its, cols) {
  const by = {};
  its.forEach(x => {
    const t = Date.UTC(+x.fcstDate.slice(0, 4), +x.fcstDate.slice(4, 6) - 1, +x.fcstDate.slice(6, 8), +x.fcstTime.slice(0, 2), 0) - 9 * 3600e3;
    (by[t] = by[t] || {})[x.category] = x.fcstValue;
  });
  return Object.keys(by).sort().map(t => [Math.round(t / 60e3)].concat(cols.map(c => c === 'PCP' || c === 'RN1' ? mm(by[t][c]) : (by[t][c] == null ? null : Number(by[t][c])))));
}

// 공식 간조: 동시에 여러 개 부르면 막히므로 하나씩 받는다. 25초가 넘으면 받은 데까지만 답한다(나머지는 다시 부르면 이어서).
const TIDE_API = 'https://apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService';
function tides(q) {
  const k = PropertiesService.getScriptProperties().getProperty('KHOA_KEY') || key(), t0 = Date.now();
  const lo = ymd(kst(new Date(Date.now() - 40 * 864e5))), hi = ymd(kst(new Date(Date.now() + 80 * 864e5)));
  const ps = q.split(';').filter(p => /^DT_\d{4}\.\d{8}$/.test(p) && p.slice(8) >= lo && p.slice(8) <= hi).slice(0, 40);
  const cache = CacheService.getScriptCache(), got = cache.getAll(ps.map(p => 't' + p)), t = {}, er = {};
  for (const p of ps) {
    if (got['t' + p]) { t[p] = JSON.parse(got['t' + p]); continue; }
    if (Date.now() - t0 > 25e3) { er[p] = 'later'; continue; }
    let code = '';
    try {
      const r = UrlFetchApp.fetch(TIDE_API + '?serviceKey=' + encodeURIComponent(k) + '&obsCode=' + p.slice(0, 7) + '&reqDate=' + p.slice(8) + '&type=json&pageNo=1&numOfRows=10', { muteHttpExceptions: true });
      code = 'http' + r.getResponseCode();
      const its = JSON.parse(r.getContentText()).body.items.item;
      const v = its.filter(x => /^[24]$/.test(String(x.extrSe))).map(x => { // 2·4 = 저조(간조)
        const m = x.predcDt.match(/\d+/g).map(Number);
        return [Math.round(Date.UTC(m[0], m[1] - 1, m[2], m[3], m[4]) / 60e3) - 540, Math.round(Number(x.predcTdlvVl))];
      });
      t[p] = v;
      cache.put('t' + p, JSON.stringify(v), 21600);
    } catch (e) { er[p] = code || 'fetch'; } // 오류 글에는 주소(인증키)가 들어갈 수 있어 내보내지 않는다
  }
  return { t: t, e: er };
}

function doGet(e) {
  if (!key()) return out({ err: 'KMA_KEY 없음' });
  if (e.parameter.t) return out(tides(String(e.parameter.t)));
  const gs = String(e.parameter.p || '').split(';').filter(g => GRID.test(g)).slice(0, 200);
  const now = e.parameter.now === '1' && gs.length <= 3;
  const cache = CacheService.getScriptCache();
  const vb = vilBase(), vk = 'v' + ymd(vb) + hm(vb);
  const res = {}, miss = [];
  const got = cache.getAll(gs.map(g => vk + g));
  gs.forEach(g => { const c = got[vk + g]; if (c) res[g] = { f: JSON.parse(c) }; else miss.push(g); });
  // 새 발표를 못 꺼낸 격자: 한 번에 20곳까지만 새로 받고(빨리 답하게), 나머지는 바로 앞에 받아 둔 값(L)으로 답한다. 다음 부를 때 이어서 받는다.
  const old = cache.getAll(miss.slice(20).map(g => 'L' + g));
  miss.slice(20).forEach(g => { const c = old['L' + g]; if (c) res[g] = { f: JSON.parse(c), old: 1 }; });
  for (let i = 0; i < Math.min(miss.length, 20); i += 20) {
    const part = miss.slice(i, i + 20);
    const rs = UrlFetchApp.fetchAll(part.map(g => { const [x, y] = g.split(','); return req('getVilageFcst', vb, x, y, 1200); }));
    part.forEach((g, k) => {
      let its = items(rs[k]);
      if (!its) { const pb = new Date(vb.getTime() - 3 * 3600e3), [x, y] = g.split(','); its = items(UrlFetchApp.fetch(req('getVilageFcst', pb, x, y, 1200).url, { muteHttpExceptions: true })); }
      if (!its) return;
      const f = rows(its, ['TMP', 'WSD', 'PCP', 'SKY', 'PTY', 'WAV']);
      res[g] = { f };
      try { cache.put(vk + g, JSON.stringify(f), 6 * 3600); cache.put('L' + g, JSON.stringify(f), 21600); } catch (er) { }
    });
  }
  if (now) {
    const nb = ncstBase(), ub = ufcBase();
    gs.forEach(g => {
      const [x, y] = g.split(','), nk = 'n' + ymd(nb) + hm(nb) + g, uk = 'u' + ymd(ub) + hm(ub) + g;
      let n = cache.get(nk), u = cache.get(uk);
      if (!n || !u) {
        const rs = UrlFetchApp.fetchAll([req('getUltraSrtNcst', nb, x, y, 20), req('getUltraSrtFcst', ub, x, y, 80)]);
        const ni = items(rs[0]), ui = items(rs[1]);
        if (ni) {
          const v = {}; ni.forEach(it => v[it.category] = Number(it.obsrValue));
          const t = Date.UTC(+ni[0].baseDate.slice(0, 4), +ni[0].baseDate.slice(4, 6) - 1, +ni[0].baseDate.slice(6, 8), +ni[0].baseTime.slice(0, 2), 0) - 9 * 3600e3;
          n = JSON.stringify({ t: Math.round(t / 60e3), tp: v.T1H, ws: v.WSD, pr: v.RN1, pty: v.PTY });
          cache.put(nk, n, 1200);
        }
        if (ui) { u = JSON.stringify(rows(ui, ['T1H', 'WSD', 'RN1', 'SKY', 'PTY', 'LGT'])); cache.put(uk, u, 1200); }
      }
      if (res[g] || n || u) { res[g] = res[g] || {}; if (n) res[g].n = JSON.parse(n); if (u) res[g].u = JSON.parse(u); }
    });
  }
  return out({ g: res, b: ymd(vb) + hm(vb) });
}
