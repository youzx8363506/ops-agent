import WecomAiBot from '@wecom/aibot-node-sdk';

const botId = process.env.WECOM_BOT_ID?.trim();
const secret = process.env.WECOM_BOT_SECRET?.trim();
const armed = process.env.WECOM_TEST_ARMED === 'yes';

if (!botId || !secret) {
  console.error('缺少 WECOM_BOT_ID 或 WECOM_BOT_SECRET 环境变量。');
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
  maxReconnectAttempts: 3,
  maxAuthFailureAttempts: 1,
});

let completed = false;
let timeout;

function finish(code) {
  if (completed) return;
  completed = true;
  if (timeout) clearTimeout(timeout);
  client.disconnect();
  setTimeout(() => process.exit(code), 100);
}

client.on('connected', () => {
  console.log('已连接企业微信长连接服务，正在认证。');
});

client.on('authenticated', () => {
  console.log('机器人认证成功。请在目标群里发送：测试运维机器人');
  timeout = setTimeout(() => {
    console.error('等待群消息超时，未发送任何消息。');
    finish(3);
  }, 120_000);
});

client.on('message.text', async (frame) => {
  if (completed) return;
  const body = frame.body ?? {};
  const target = body.chattype === 'group' ? body.chatid : body.from?.userid;
  if (!target) {
    console.error('收到消息，但未找到可回复的会话标识。');
    finish(4);
    return;
  }

  console.log(`收到${body.chattype === 'group' ? '群聊' : '单聊'}测试消息。`);
  if (!armed) {
    console.log('当前未设置 WECOM_TEST_ARMED=yes，因此不发送回复。');
    finish(0);
    return;
  }

  try {
    await client.sendMessage(target, {
      msgtype: 'markdown',
      markdown: {
        content: '### NewsMES 运维监控\n\n企业微信连接测试成功。后续仅在前后端进程异常或恢复时发送通知。',
      },
    });
    console.log('测试消息发送成功。');
    finish(0);
  } catch (error) {
    console.error(`测试消息发送失败：${error?.message ?? String(error)}`);
    finish(5);
  }
});

client.on('error', (error) => {
  console.error(`企业微信连接错误：${error?.message ?? String(error)}`);
});

client.on('auth.failure', () => {
  console.error('机器人认证失败，请检查 Bot ID、Secret 或重新生成 Secret。');
  finish(6);
});

process.on('SIGINT', () => finish(130));
process.on('SIGTERM', () => finish(143));

client.connect();
