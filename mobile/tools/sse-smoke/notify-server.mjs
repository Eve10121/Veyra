// 只用来验「后台通知」这条链路：连着 adb reverse 的端口，连上 6 秒后吐一条 reply。
//
//   node tools/sse-smoke/notify-server.mjs 18099
//   adb reverse tcp:18099 tcp:18099
//   （手机 app 的 server_url 指向 http://127.0.0.1:18099/?t=smoke）
import { createServer } from 'node:http';

const port = Number(process.argv[2] || 18099);
let seq = 0;

createServer((req, res) => {
  if (req.url.startsWith('/api/events')) {
    if (req.headers['x-auth-token'] !== 'smoke') {
      res.writeHead(401).end();
      return;
    }
    res.writeHead(200, {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache',
      Connection: 'close',
    });
    res.write(': hello\n\n');
    const timer = setInterval(() => {
      seq += 1;
      res.write(`data: {"type":"reply","text":"后台通知测试 ${seq}"}\n\n`);
      console.log('sent reply', seq);
    }, 6000);
    req.on('close', () => clearInterval(timer));
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
  res.end('<!doctype html><meta name="viewport" content="width=device-width"><h1>mock</h1>');
}).listen(port, '127.0.0.1', () => console.log(`notify mock on ${port}`));
