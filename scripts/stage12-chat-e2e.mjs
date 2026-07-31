const endpoint = "http://127.0.0.1:9223";
const created = await fetch(`${endpoint}/json/new?http://127.0.0.1:5173`, { method: "PUT" }).then((r) => r.json());
const ws = new WebSocket(created.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
let id = 0;
const pending = new Map();
ws.onmessage = ({ data }) => {
  const message = JSON.parse(data);
  if (message.id && pending.has(message.id)) {
    const waiter = pending.get(message.id); pending.delete(message.id);
    message.error ? waiter.reject(new Error(message.error.message)) : waiter.resolve(message.result);
  }
};
const cdp = (method, params = {}) => new Promise((resolve, reject) => {
  const callId = ++id; pending.set(callId, { resolve, reject });
  ws.send(JSON.stringify({ id: callId, method, params }));
});
const evaluate = async (expression) => {
  const value = await cdp("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (value.exceptionDetails) throw new Error(value.exceptionDetails.text);
  return value.result.value;
};
await cdp("Page.enable"); await cdp("Runtime.enable");
await new Promise((resolve) => setTimeout(resolve, 3000));
if (!await evaluate(`(() => {const b=document.querySelector('button[aria-label="Open OMAI Chat"]'); if(!b)return false;b.click();return true})()`)) throw new Error("drawer missing");
await new Promise((resolve) => setTimeout(resolve, 700));
if (!await evaluate(`(() => {const t=document.querySelector('#chat-input');if(!t)return false;Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(t,'@docs What is the local vector infrastructure verification code?');t.dispatchEvent(new Event('input',{bubbles:true}));return true})()`)) throw new Error("input missing");
await new Promise((resolve) => setTimeout(resolve, 300));
if (!await evaluate(`(() => {const b=document.querySelector('button.chat-send');if(!b||b.disabled)return false;b.click();return true})()`)) throw new Error("send unavailable");
let result;
for (let i=0;i<180;i+=1) {
  await new Promise((resolve) => setTimeout(resolve, 1000));
  result=await evaluate(`(() => {const m=[...document.querySelectorAll('.chat-message')].at(-1);return {text:m?.innerText??'',busy:!!document.querySelector('button.chat-stop'),error:document.querySelector('[role="alert"]')?.textContent??null}})()`);
  if(result.error) throw new Error(result.error);
  if(!result.busy && result.text) break;
}
console.log(JSON.stringify(result));
if(!result?.text?.includes('VECTOR-384-PERSIST') || !result.text.includes('stage12-smoke.md')) process.exitCode=1;
ws.close();
