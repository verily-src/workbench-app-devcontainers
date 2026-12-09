// Echoes every WebSocket message back in the order received. HTTP GET returns 200 for health checks.
const http = require("http");
const {WebSocketServer} = require("ws");

const server = http.createServer((req, res) => {
  res.writeHead(200, {"Content-Type": "text/plain"});
  res.end("websocket-echo\n");
});

const wss = new WebSocketServer({server, maxPayload: 64 * 1024 * 1024});
wss.on("connection", (ws) => {
  ws.on("message", (data, isBinary) => ws.send(data, {binary: isBinary}));
});

server.listen(8080, "0.0.0.0");
