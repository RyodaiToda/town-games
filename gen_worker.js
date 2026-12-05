// 街を作る処理 (make.html から Web Worker として動かす)。
//   1. Pyodide (ブラウザの中で動く Python) を読み込み、tools/ の変換スクリプトをそのまま入れる
//   2. 地図データを取ってくる: OpenStreetMap (Overpass API)、国土地理院の標高タイルと基盤地図情報 (建物の外周線)
//   3. tools/osm_to_town.py を実行して .town を作り、ページへ返す
// 取ってくる範囲と Overpass への問い合わせは Python 側 (cities.py の at_config、osm_fetch.py の osm_query) から受け取るので、Windows 版と同じ物になる。
// 外部に送るのは緯度経度の範囲とタイル番号だけ。
importScripts('https://cdn.jsdelivr.net/pyodide/v0.26.4/full/pyodide.js');

var TOOLS = ['cities.py', 'osm_fetch.py', 'osm_to_town.py', 'geom2d.py', 'niihama_landmarks.py', 'generic_landmarks.py', 'blank_landmarks.py'];
var OVERPASS = ['https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter', 'https://overpass.kumi.systems/api/interpreter'];
var GSI = 'https://cyberjapandata.gsi.go.jp/xyz/';

function say(step, text, frac) { postMessage({ type: 'status', step: step, text: text, frac: frac }); }
function log(s) { postMessage({ type: 'log', text: String(s) }); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
function tileXY(lat, lon, z) {
  var n = Math.pow(2, z), r = lat * Math.PI / 180;
  return [(lon + 180) / 360 * n, (1 - Math.asinh(Math.tan(r)) / Math.PI) / 2 * n];
}
function tilesIn(bbox, z) {   // bbox = [南, 西, 北, 東]
  var a = tileXY(bbox[2], bbox[1], z), b = tileXY(bbox[0], bbox[3], z), out = [];
  for (var x = Math.floor(a[0]); x <= Math.floor(b[0]); x++)
    for (var y = Math.floor(a[1]); y <= Math.floor(b[1]); y++) out.push([x, y]);
  return out;
}
// 同時に n 本ずつ取ってくる
function pool(items, n, fn, onProgress) {
  var i = 0, done = 0;
  function next() {
    if (i >= items.length) return Promise.resolve();
    var it = items[i++];
    return fn(it).then(function () { done++; if (onProgress) onProgress(done, items.length); return next(); });
  }
  var ws = [];
  for (var k = 0; k < n; k++) ws.push(next());
  return Promise.all(ws);
}
// 無い (404) なら null。一時的な失敗は 3 回までやり直す
async function getTile(url, asJson) {
  for (var attempt = 0; attempt < 3; attempt++) {
    try {
      var r = await fetch(url);
      if (r.status === 404) return null;
      if (r.ok) return asJson ? await r.json() : new Uint8Array(await r.arrayBuffer());
    } catch (e) { /* やり直す */ }
    await sleep(800 * (attempt + 1));
  }
  throw new Error('地図タイルを取得できませんでした: ' + url);
}

async function fetchOsm(query) {
  var last = null;
  for (var attempt = 0; attempt < 3; attempt++) {   // 混んでいると 502 / 504 が返るので、間を空けて全部のサーバーをやり直す
    for (var k = 0; k < OVERPASS.length; k++) {
      try {
        say('osm', 'OpenStreetMap から建物と道を取得中… (混んでいると 1 分ほどかかります)');
        var r = await fetch(OVERPASS[k], { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body: 'data=' + encodeURIComponent(query) });
        if (!r.ok) throw new Error('HTTP ' + r.status);
        var text = await r.text();
        if (text.charAt(0) !== '{') throw new Error('サーバーが混んでいます: ' + text.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 160));
        var js = JSON.parse(text);
        if (!js.elements || !js.elements.length) throw new Error('この範囲には地図データがありません');
        if (js.remark) throw new Error(String(js.remark).slice(0, 120));
        log('osm: ' + (text.length / 1e6).toFixed(1) + ' MB, ' + js.elements.length + ' elements (' + OVERPASS[k] + ')');
        return text;
      } catch (e) { last = e; log('osm failed: ' + OVERPASS[k] + ' ' + e.message); }
    }
    say('osm', 'OpenStreetMap のサーバーが混んでいます。少し待ってやり直します…');
    await sleep(8000 * (attempt + 1));
  }
  throw new Error('OpenStreetMap のデータを取得できませんでした (' + (last && last.message) + ')。少し待ってからもう一度試してください');
}

async function main(job) {
  var t0 = Date.now();
  say('py', '変換プログラム (Python) を準備中…');
  var py = await loadPyodide();
  await py.loadPackage('pillow');
  py.FS.mkdirTree('/work/tools');
  py.FS.mkdirTree('/work/scenes');
  py.FS.mkdirTree('/work/data/custom/dem');
  py.FS.mkdirTree('/work/data/custom/dem14');
  await Promise.all(TOOLS.map(function (f) {
    return fetch('gen/' + f).then(function (r) { if (!r.ok) throw new Error('gen/' + f + ' がありません'); return r.text(); }).then(function (t) { py.FS.writeFile('/work/tools/' + f, t); });
  }));
  py.setStdout({ batched: log });
  py.setStderr({ batched: log });
  var argv = ['osm_to_town.py', '--at', job.lat + ',' + job.lon, '--size', String(job.size), '--name', 'custom'];
  py.globals.set('ARGV', py.toPy(argv));
  // 範囲と問い合わせを Python 側から受け取る
  var cfg = JSON.parse(py.runPython(
    "import sys, json\nsys.argv = list(ARGV)\nsys.path.insert(0, '/work/tools')\nimport osm_fetch\n" +
    "json.dumps({'bbox': osm_fetch.BBOX, 'dem_bbox': osm_fetch.DEM_BBOX, 'dem_zoom': osm_fetch.DEM_ZOOM, 'terrain_zoom': osm_fetch.TERRAIN_ZOOM, 'query': osm_fetch.osm_query()})"));
  log('ready in ' + ((Date.now() - t0) / 1000).toFixed(1) + ' s');

  // OpenStreetMap と地理院タイルは並行して取る
  var osmP = fetchOsm(cfg.query).then(function (text) { py.FS.writeFile('/work/data/custom/osm.json', text); });
  var b = cfg.bbox, dem = tilesIn(cfg.dem_bbox, cfg.dem_zoom), dem14 = tilesIn([b[0] - 0.003, b[1] - 0.003, b[2] + 0.003, b[3] + 0.003], cfg.terrain_zoom), fgd = tilesIn(b, 18);
  var feats = [], keep = { BldL: 1, WL: 1, Cstline: 1, RailCL: 1 };
  var total = dem.length + dem14.length + fgd.length, got = 0;
  function tick() { got++; postMessage({ type: 'tiles', done: got, total: total }); }
  var gsiP = pool(dem, 4, function (t) {
    return getTile(GSI + 'dem_png/' + cfg.dem_zoom + '/' + t[0] + '/' + t[1] + '.png').then(function (d) { if (d) py.FS.writeFile('/work/data/custom/dem/' + cfg.dem_zoom + '_' + t[0] + '_' + t[1] + '.png', d); tick(); });
  }).then(function () {
    return pool(dem14, 4, function (t) {
      return getTile(GSI + 'dem_png/' + cfg.terrain_zoom + '/' + t[0] + '/' + t[1] + '.png').then(function (d) { if (d) py.FS.writeFile('/work/data/custom/dem14/' + cfg.terrain_zoom + '_' + t[0] + '_' + t[1] + '.png', d); tick(); });
    });
  }).then(function () {
    return pool(fgd, 8, function (t) {
      return getTile(GSI + 'experimental_fgd/18/' + t[0] + '/' + t[1] + '.geojson', true).then(function (js) {
        ((js && js.features) || []).forEach(function (f) {
          var p = f.properties || {};
          if (!keep[p['class']] || !f.geometry || f.geometry.type !== 'LineString') return;
          feats.push({ fid: p.fid || '', 'class': p['class'], type: p.type || '', pts: f.geometry.coordinates.map(function (c) { return [+c[0].toFixed(7), +c[1].toFixed(7)]; }) });
        });
        tick();
      });
    });
  });
  await Promise.all([osmP, gsiP]);
  py.FS.writeFile('/work/data/custom/fgd.json', JSON.stringify(feats));
  log('fetched in ' + ((Date.now() - t0) / 1000).toFixed(1) + ' s (dem ' + dem.length + ', dem14 ' + dem14.length + ', fgd ' + fgd.length + ' tiles, ' + feats.length + ' features)');

  say('convert', '街を組み立て中… (建物・道・地形を作っています。10〜30 秒)');
  var t1 = Date.now();
  await py.runPythonAsync("import runpy\nsys.argv = list(ARGV)\nrunpy.run_path('/work/tools/osm_to_town.py', run_name='__main__')");
  var out = py.FS.readFile('/work/scenes/custom.town', { encoding: 'utf8' });
  log('converted in ' + ((Date.now() - t1) / 1000).toFixed(1) + ' s, total ' + ((Date.now() - t0) / 1000).toFixed(1) + ' s, ' + (out.length / 1e6).toFixed(1) + ' MB');
  postMessage({ type: 'done', text: out, seconds: (Date.now() - t0) / 1000 });
}

onmessage = function (e) {
  main(e.data).catch(function (err) { postMessage({ type: 'error', text: String((err && err.message) || err) }); });
};
