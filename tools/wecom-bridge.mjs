import { createServer } from 'node:http';
import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import WecomAiBot from '@wecom/aibot-node-sdk';

const botId = process.env.WECOM_BOT_ID?.trim();
const secret = process.env.WECOM_BOT_SECRET?.trim();
const bridgeToken = process.env.WECOM_BRIDGE_TOKEN?.trim() ?? '';
const host = process.env.WECOM_BRIDGE_HOST?.trim() || '127.0.0.1';
const port = Number.parseInt(process.env.WECOM_BRIDGE_PORT || '8786', 10);
const targetFile = resolve(process.env.WECOM_TARGET_FILE || 'data/wecom-target.json');

if (!botId || !secret) {
  console.error('缺少 WECOM_BOT_ID 或 WECOM_BOT_SECRET 环境变量。');
  process.exit(2);
}
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  console.error('WECOM_BRIDGE_PORT 必须是 1-65535 的整数。');
  process.exit(2);
}

const logger = {
  debug() {},
  info() {},
  warn(message) { console.warn(`[SDK] ${message}`); },
  error(message) { console.error(`[SDK] ${message}`); },
};
const client = new WecomAiBot.WSClient({
  botId,
  secret,
  logger,
  maxReconnectAttempts: 20,
  maxAuthFailureAttempts: 3,
});

let authenticated = false;
let target = await loadTarget();

async function loadTarget() {
  try {
    const parsed = JSON.parse(await readFile(targetFile, 'utf8'));
    return parsed?.id ? parsed : null;
  } catch (error) {
    if (error?.code !== 'ENOENT') console.warn(`读取目标会话失败：${error.message}`);
    return null;
  }
}

async function saveTarget(value) {
  await mkdir(dirname(targetFile), { recursive: true });
  const temporary = `${targetFile}.tmp`;
  await writeFile(temporary, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
  await rename(temporary, targetFile);
}

function jsonResponse(response, status, body) {
  const encoded = Buffer.from(JSON.stringify(body));
  response.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Content-Length': encoded.length,
  });
  response.end(encoded);
}

async function readJson(request) {
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 64 * 1024) throw new Error('请求内容超过 64 KB');
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString('utf8'));
}

function isAuthorized(request) {
  if (!bridgeToken) return true;
  return request.headers.authorization === `Bearer ${bridgeToken}`;
}

const server = createServer(async (request, response) => {
  try {
    const url = new URL(request.url || '/', `http://${host}:${port}`);
    if (request.method === 'GET' && url.pathname === '/health') {
      jsonResponse(response, 200, {
        ok: authenticated,
        authenticated,
        target_bound: Boolean(target?.id),
        target_type: target?.type ?? null,
      });
      return;
    }
    if (request.method !== 'POST' || url.pathname !== '/notify') {
      jsonResponse(response, 404, { ok: false, error: 'not found' });
      return;
    }
    if (!isAuthorized(request)) {
      jsonResponse(response, 401, { ok: false, error: 'unauthorized' });
      return;
    }
    if (!authenticated) {
      jsonResponse(response, 503, { ok: false, error: '企业微信机器人尚未认证' });
      return;
    }
    if (!target?.id) {
      jsonResponse(response, 409, { ok: false, error: '尚未绑定目标会话，请向机器人发送“绑定监控群”' });
      return;
    }
    const body = await readJson(request);
    const markdown = String(body.markdown || body.content || '').trim();
    if (!markdown) {
      jsonResponse(response, 400, { ok: false, error: 'markdown 不能为空' });
      return;
    }
    await client.sendMessage(target.id, {
      msgtype: 'markdown',
      markdown: { content: markdown.slice(0, 20000) },
    });
    jsonResponse(response, 200, { ok: true });
  } catch (error) {
    console.error(`本地桥接请求失败：${error?.message ?? String(error)}`);
    jsonResponse(response, 500, { ok: false, error: error?.message ?? String(error) });
  }
});

client.on('connected', () => console.log('已连接企业微信长连接服务，正在认证。'));
client.on('authenticated', () => {
  authenticated = true;
  console.log(`机器人认证成功。${target ? `已加载${target.type === 'group' ? '群聊' : '单聊'}目标。` : '请在目标群中 @机器人 发送“绑定监控群”。'}`);
});
client.on('disconnected', () => { authenticated = false; });
client.on('auth.failure', () => {
  authenticated = false;
  console.error('机器人认证失败，请检查 Bot ID 和 Secret。');
});
client.on('error', (error) => console.error(`企业微信连接错误：${error?.message ?? String(error)}`));

client.on('message.text', async (frame) => {
  const body = frame.body ?? {};
  const content = String(body.text?.content || '').trim();
  if (!content.includes('绑定监控群')) return;
  const id = body.chattype === 'group' ? body.chatid : body.from?.userid;
  if (!id) {
    console.error('收到绑定命令，但事件中没有会话标识。');
    return;
  }
  target = {
    id,
    type: body.chattype === 'group' ? 'group' : 'single',
    bound_at: new Date().toISOString(),
  };
  try {
    await saveTarget(target);
    await client.sendMessage(id, {
      msgtype: 'markdown',
      markdown: { content: `### NewsMES 运维监控\n\n${target.type === 'group' ? '当前群聊' : '当前单聊'}绑定成功。后续异常和恢复通知将发送到这里。` },
    });
    console.log(`${target.type === 'group' ? '群聊' : '单聊'}目标绑定成功。`);
  } catch (error) {
    console.error(`保存或回复绑定结果失败：${error?.message ?? String(error)}`);
  }
});

function shutdown() {
  server.close();
  client.disconnect();
}
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);

server.listen(port, host, () => {
  console.log(`本地企业微信桥接已监听：http://${host}:${port}`);
});
client.connect();
