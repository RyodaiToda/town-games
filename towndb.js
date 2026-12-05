// 自分で作った街の保存場所 (このブラウザの中の IndexedDB)。index.html、make.html、play.html が使う。
//   meta: 一覧に出す情報 {id, name, lat, lon, size, created, bytes}   data: 街のデータ本体 {id, text}
var TownDB = (function () {
  function open() {
    return new Promise(function (res, rej) {
      var r = indexedDB.open('town-games', 1);
      r.onupgradeneeded = function () {
        r.result.createObjectStore('meta', { keyPath: 'id' });
        r.result.createObjectStore('data', { keyPath: 'id' });
      };
      r.onsuccess = function () { res(r.result); };
      r.onerror = function () { rej(r.error); };
    });
  }
  function run(mode, fn) {
    return open().then(function (db) {
      return new Promise(function (res, rej) {
        var t = db.transaction(['meta', 'data'], mode), out;
        out = fn(t.objectStore('meta'), t.objectStore('data'));
        t.oncomplete = function () { res(out && out.result); db.close(); };
        t.onerror = t.onabort = function () { rej(t.error); db.close(); };
      });
    });
  }
  return {
    list: function () { return run('readonly', function (m) { return m.getAll(); }).then(function (a) { return (a || []).sort(function (x, y) { return y.created - x.created; }); }); },
    meta: function (id) { return run('readonly', function (m) { return m.get(id); }); },
    text: function (id) { return run('readonly', function (m, d) { return d.get(id); }).then(function (r) { return r && r.text; }); },
    save: function (meta, text) { return run('readwrite', function (m, d) { m.put(meta); d.put({ id: meta.id, text: text }); }); },
    remove: function (id) { return run('readwrite', function (m, d) { m.delete(id); d.delete(id); }); },
  };
})();
