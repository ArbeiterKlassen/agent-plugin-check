"""Check the local accessibility adapter without any host account or real history."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="requires Node")
def test_dsh_accessibility_mapping():
    script = """
import { dshProbe } from './integrations/dsh-driver.mjs'
import assert from 'node:assert/strict'
const sample = dshProbe('Alpha', 'Beta')
const env = { pid: 7, plugin: 'test', tools: ['read'], sent: 0 }
const tree = [
  'document (文档) Alpha — DeepSeek Harness',
  'button (按钮) 会话面板 ID: dsh-session-panel-toggle-primary',
  'tree item (树项目) (selectable) Alpha',
  'tree item (树项目) (selectable) Beta',
  'button (按钮) 125 轮 156 步',
  'text (文本) 已完成',
  'text (文本) private sample',
  'button (按钮) 复制',
  'button (按钮) 好的回答',
  'text field (编辑) (settable, string) 发消息或创建任务',
  'button (按钮) (disabled) 发送消息',
].join('\\n')
const first = sample(tree, env)
assert.equal(first.thread, 'original')
assert.equal(first.turns, 125)
assert(!JSON.stringify(first).includes('private sample'))
assert.deepEqual(first, sample(tree, env))
assert.notEqual(first.last, sample(tree.replace('sample','changed'), env).last)
assert.throws(() => sample(tree.replace('primary','different'), env))
assert.throws(() => sample(tree.replace('Alpha —','Beta —'), env))
const alternate = tree.replace('Alpha —','Beta —').replace('primary','other').replace('好的回答','')
assert.equal(sample(alternate, env).last, null)
assert.throws(() => sample(tree.replace('好的回答',''), env))
assert.equal(sample(tree+'\\ntext (文本) 历史加载失败',env).no_errors,false)
assert.equal(sample(tree.replace('创建任务','创建任务 Value: draft'),env).draft_empty,false)
"""
    subprocess.run(
        ["node", "--input-type=module"],
        input=script,
        encoding="utf-8",
        cwd=Path(__file__).resolve().parents[1],
        check=True,
        timeout=15,
    )
