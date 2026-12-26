// Trusted controller side. The caller owns the UI, the process check and send counter.
// Consume only the returned object. Do not retain trees, titles, IDs or replies in logs.
import { createHmac, randomBytes } from 'node:crypto'

export function dshProbe(original, alternate) {
  if (!original || !alternate || original === alternate) throw Error('expected two distinct titles')
  const labels = new Map([[original, 'original'], [alternate, 'alternate']])
  const identities = new Map()
  const key = randomBytes(32)
  function tag(value) {
    return createHmac('sha256', key).update(value).digest('hex')
  }
  return function sample(tree, {pid, plugin, tools, sent}) {
    const rows = tree.split('\n').map(s => s.trim().replace(/^\d+\s+/, ''))
    const one = pattern => {
      const hits = rows.filter(s => pattern.test(s))
      if (hits.length !== 1) throw Error('missing or ambiguous control')
      return hits[0].match(pattern)[1]
    }
    const title = one(/^document \(文档\) (.+) — DeepSeek Harness(?: Value: dsh-app:\/\/app\/.*)?$/)
    const thread = labels.get(title)
    if (!thread) throw Error('unexpected conversation')
    const id = tag(one(/^button \(按钮\) 会话面板 ID: dsh-session-panel-toggle-(\S+)$/))
    if ((identities.has(thread) && identities.get(thread) !== id) ||
        (!identities.has(thread) && [...identities.values()].includes(id))) throw Error('session changed')
    identities.set(thread, id)
    const sidebar = []
    for (const [label, alias] of labels) {
      const prefix = 'tree item (树项目) (selectable) ' + label
      const found = rows.filter(s => s === prefix || s.startsWith(prefix + ' '))
      if (found.length > 1) throw Error('ambiguous session in sidebar')
      if (found.length) sidebar.push(alias)
    }
    const turns = Number(one(/^button \(按钮\) (\d+) 轮 \d+ 步/))
    // The alternate is an identity check only. Never read or tag its message body.
    const last = thread === 'original' ? lastReply(rows) : null
    function lastReply(rows) {
    const end = rows.findLastIndex(s => s.endsWith(') 好的回答')) - 1
    const start = rows.slice(0, end).findLastIndex(s =>
      s === 'text (文本) 已完成' || /^button \(按钮\) \(disabled\) 已完成，用时/.test(s))
    if (start < 0 || end <= start || rows[end] !== 'button (按钮) 复制') throw Error('missing final reply')
    const body = rows.slice(start + 1, end).filter(s => s.startsWith('text (文本) '))
    if (!body.length) throw Error('no visible text in reply')
    return tag(JSON.stringify(body))
    }
    const input = one(/^(text field \(编辑\) \(settable, string\) 发消息或创建任务.*)$/)
    return {
      thread, pid, last, turns, sidebar,
      editable: !input.includes('(disabled)'), draft_empty: !input.includes(' Value:'),
      idle: rows.includes('button (按钮) (disabled) 发送消息') &&
        !rows.some(s => /^button \(按钮\) (?:停止生成|停止回复)/.test(s)),
      no_errors: !rows.some(s => /^(?:alert|text) \([^)]+\) (?:工具注册失败|历史加载失败|会话加载失败|插件加载失败)/.test(s)),
      plugin, tools, sent
    }
  }
}
