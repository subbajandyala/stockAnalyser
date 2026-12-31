// View edition: the user's own Kite key, the daily Kite login and the data engine. Keys stay on this computer, locked by Windows.
'use strict';
const fs = require('fs'), path = require('path'), { Kite } = require('./kite'), { Feed } = require('./feed');
exports.setup = ({ app, BrowserWindow, ipcMain, safeStorage, session, testDir, win }) => {
  const dir = app.getPath('userData'), file = path.join(dir, 'kite.json'), base = (testDir && process.env.MPT_TEST_KITE) || undefined;
  const lock = (s) => s ? safeStorage.encryptString(s).toString('base64') : '', open = (s) => s ? safeStorage.decryptString(Buffer.from(s, 'base64')) : '';
  const read = () => { try { const c = JSON.parse(fs.readFileSync(file, 'utf8')); return { key: open(c.key), secret: open(c.secret), token: open(c.token), sound: c.sound !== false }; } catch { return { key: '', secret: '', token: '', sound: true }; } };
  const write = (c) => { if (!safeStorage.isEncryptionAvailable()) throw new Error('Windows could not protect the key'); fs.mkdirSync(dir, { recursive: true }); fs.writeFileSync(file, JSON.stringify({ key: lock(c.key), secret: lock(c.secret), token: lock(c.token), sound: c.sound !== false })); };
  const kite = new Kite(base, base && { quote: 300, historical: 40, other: 10 }), emit = (t, d) => { const w = win(); if (w && !w.isDestroyed()) w.webContents.send('feed', t, d); }, feed = new Feed(kite, dir, emit);

  function start() {
    const c = read(); if (!c.key || !c.secret) { emit('conn', { c: 'setup', text: 'Not connected' }); return; }
    if (!c.token) { emit('conn', { c: 'login', text: 'Log in to Kite for today' }); return; }
    kite.key = c.key; kite.token = c.token; feed.start();
  }
  // Opens Zerodha's own login page. The password is typed there and never reaches this app; only the one-time code in the final address does.
  let busy = null;
  function login() {
    if (busy) { busy.focus(); return; }
    const c = read(); if (!c.key || !c.secret) throw new Error('Enter the Kite API key and secret first');
    const ses = session.fromPartition('persist:kite');
    const w = busy = new BrowserWindow({ parent: win(), width: 520, height: 760, title: 'Log in to Kite', autoHideMenuBar: true, webPreferences: { session: ses, sandbox: true, contextIsolation: true, nodeIntegration: false } });
    let used = false;
    ses.webRequest.onBeforeRequest((d, next) => {
      let u; try { u = new URL(d.url); } catch { return next({}); }
      const code = d.resourceType === 'mainFrame' && !/(^|\.)(zerodha\.com|kite\.trade)$/.test(u.hostname) && u.searchParams.get('request_token');
      if (!code || used) return next({});
      used = true; next({ cancel: true });
      kite.session(c.key, c.secret, code).then((token) => { write({ ...read(), token }); start(); }, (e) => emit('conn', { c: 'login', text: 'Kite login failed: ' + String(e.message).slice(0, 80) })).finally(() => { if (!w.isDestroyed()) w.close(); });
    });
    w.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    w.on('closed', () => { busy = null; ses.webRequest.onBeforeRequest(null); });
    w.loadURL((testDir && process.env.MPT_TEST_LOGIN) || kite.loginUrl(c.key)).catch(() => {});
  }
  ipcMain.handle('view:login', login); ipcMain.handle('view:start', start);
  ipcMain.on('view:stop', () => feed.stop()); ipcMain.on('view:ask', (_, s) => feed.ask(s));
  return {
    settings: () => { const c = read(); return { key: c.key, hasSecret: !!c.secret, sound: c.sound }; },            // the secret and the token never go to the page
    save: (n) => { const c = read(); if (!('key' in n)) { write({ ...c, sound: n.sound }); return; } const key = String(n.key || '').trim(), secret = String(n.secret || '').trim() || (key === c.key ? c.secret : ''); write({ key, secret, sound: 'sound' in n ? n.sound : c.sound, token: key === c.key && secret === c.secret ? c.token : '' }); }
  };
};
