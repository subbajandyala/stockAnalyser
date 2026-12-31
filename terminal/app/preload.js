const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('desk', {
  getCfg: () => ipcRenderer.invoke('cfg:get'),
  setCfg: (c) => ipcRenderer.invoke('cfg:set', c),
  autostart: (on) => ipcRenderer.invoke('autostart', on),
  notify: (n) => ipcRenderer.send('notify', n)
});
