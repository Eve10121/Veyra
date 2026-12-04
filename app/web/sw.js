/* Veyra PWA service worker.
 *
 * 只做一件事：让 Chrome 认为这是一个可安装的 PWA。
 * 不缓存任何请求——聊天、图片、SSE 都必须实时走电脑，缓存反而会出旧数据。
 * 真正的“离线可用”不在目标里：电脑关机时手机本来也连不上。
 */
self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener('fetch', () => {
  /* 不调用 respondWith：交给浏览器正常走网络。 */
});
