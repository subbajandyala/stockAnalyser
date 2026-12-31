const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('desk', {
  getCfg: () => ipcRenderer.invoke('cfg:get'),
  setCfg: (c) => ipcRenderer.invoke('cfg:set', c),
  autostart: (on) => ipcRenderer.invoke('autostart', on),
  notify: (n) => ipcRenderer.send('notify', n),
  // view edition only: the data engine runs in this app instead of on a droplet
  login: () => ipcRenderer.invoke('view:login'),
  start: () => ipcRenderer.invoke('view:start'),
  stop: () => ipcRenderer.send('view:stop'),
  ask: (sym) => ipcRenderer.send('view:ask', String(sym)),
  onFeed: (f) => ipcRenderer.on('feed', (_, t, d) => f(t, d))
});
