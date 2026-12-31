// Window, tray, Windows notifications and the saved connection. No trading logic lives here.
// Two apps are built from this folder: the owner's Terminal, and MarketPulse View (edition "view"), which has no droplet and no buttons.
const { app, BrowserWindow, Tray, Menu, Notification, ipcMain, safeStorage, shell, nativeImage, session } = require('electron');
const fs = require('fs');
const path = require('path');

const view = require('./package.json').edition === 'view' || process.argv.includes('--view'), NAME = view ? 'MarketPulse View' : 'MarketPulse Terminal';
const demo = process.argv.includes('--demo');
const testDir = process.env.MPT_TEST_DIR;                       // tests keep their own settings folder
if (testDir) app.setPath('userData', testDir);
const cfgFile = () => path.join(app.getPath('userData'), 'connection.json');
let win, tray, quitting = false, kite = null;

function readCfg() {
  try {
    const c = JSON.parse(fs.readFileSync(cfgFile(), 'utf8'));
    const key = c.key ? safeStorage.decryptString(Buffer.from(c.key, 'base64')) : '';
    return { host: c.host || '', key, sound: c.sound !== false };
  } catch { return { host: '', key: '', sound: true }; }
}

function writeCfg(c) {
  if (!safeStorage.isEncryptionAvailable()) throw new Error('Windows could not protect the key');
  fs.mkdirSync(path.dirname(cfgFile()), { recursive: true });
  fs.writeFileSync(cfgFile(), JSON.stringify({
    host: String(c.host || ''), sound: c.sound !== false,
    key: c.key ? safeStorage.encryptString(String(c.key)).toString('base64') : '' }));
}

function show() { if (win) { if (win.isMinimized()) win.restore(); win.show(); win.focus(); } }

function create() {
  win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 1080, minHeight: 680, show: false, backgroundColor: '#0d1014',
    title: NAME, icon: path.join(__dirname, 'icon.png'), autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: true,
      nodeIntegration: false, backgroundThrottling: false } });
  win.loadFile(path.join(__dirname, 'ui', 'index.html'));
  win.once('ready-to-show', () => win.show());
  win.on('close', (e) => { if (!quitting && !testDir) { e.preventDefault(); win.hide(); } });
  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https:\/\/(www\.)?tradingview\.com(\/|$)/.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  win.webContents.on('will-navigate', (e) => e.preventDefault());
}

if (!app.requestSingleInstanceLock()) app.quit();
else {
  app.on('second-instance', show);
  app.setAppUserModelId(view ? 'in.marketpulse.view' : 'in.marketpulse.terminal');
  app.whenReady().then(() => {
    ipcMain.handle('cfg:get', () => ({ ...(kite ? kite.settings() : readCfg()), demo, view, version: app.getVersion(),
      autostart: app.getLoginItemSettings().openAtLogin }));
    ipcMain.handle('cfg:set', (_, c) => { if (kite) kite.save(c); else writeCfg(c); return true; });
    if (view) kite = require('./view').setup({ app, BrowserWindow, ipcMain, safeStorage, session, testDir, win: () => win });
    ipcMain.handle('autostart', (_, on) => { app.setLoginItemSettings({ openAtLogin: !!on }); return !!on; });
    ipcMain.on('notify', (_, n) => {
      if (testDir || !Notification.isSupported()) return;
      const x = new Notification({ title: String(n.title).slice(0, 120), body: String(n.body).slice(0, 240),
        silent: true, urgency: n.sev >= 3 ? 'critical' : 'normal' });
      x.on('click', show);
      x.show();
      if (n.sev >= 3 && win && !win.isFocused()) win.flashFrame(true);
    });
    create();
    win.on('focus', () => win.flashFrame(false));
    if (!testDir) {
      tray = new Tray(nativeImage.createFromPath(path.join(__dirname, 'icon.png')).resize({ width: 16, height: 16 }));
      tray.setToolTip(NAME);
      tray.setContextMenu(Menu.buildFromTemplate([{ label: 'Open', click: show }, { type: 'separator' },
        { label: 'Quit', click: () => { quitting = true; app.quit(); } }]));
      tray.on('click', show);
    }
  });
  app.on('before-quit', () => { quitting = true; });
  app.on('window-all-closed', () => app.quit());
}
