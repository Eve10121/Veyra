// SSE 冒烟测试用的假服务端：模仿 chat_web 的 /api/events 帧格式
// （冒号保活注释 + 单行 data + 多行 data），发完就关。
import { createServer } from 'node:http';

const port = Number(process.argv[2] || 18099);

const frames = [
  ': hello\n\n',
  ': ping\n\n',
  'data: {"type":"status","state":"thinking"}\n\n',
  'data: {"type":"reply","text":"你好呀"}\n\n',
  'data: {"type":"reply",\ndata: "text":"多行"}\n\n',
];

createServer((req, res) => {
  if (!req.url.startsWith('/api/events')) {
    res.writeHead(404).end();
    return;
  }
  if (req.headers['x-auth-token'] !== 'smoke') {
    res.writeHead(401).end();
    return;
  }
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache',
    Connection: 'close',
  });
  let i = 0;
  const timer = setInterval(() => {
    if (i >= frames.length) {
      clearInterval(timer);
      res.end();
      return;
    }
    res.write(frames[i++]);
  }, 60);
}).listen(port, '127.0.0.1', () => console.log(`mock sse on ${port}`));
