// 剧场消息编辑的纯逻辑（PC 与手机离线端共用，零依赖）。
//
// 为什么要单独抽出来：编辑用户消息时除了改文本，还要「截断该楼之后的所有楼层 + 回滚楼层变量
// + 立刻重新生成」，这些规则不该散落在 UI 回调里。这里只算「改完之后的会话长什么样」，
// 落盘与触发生成由调用方（theater-ui.js）负责，因此可以纯函数单测。
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VeyraTheater = root.VeyraTheater || {};
    root.VeyraTheater.msgEdit = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  /** 取「第 index 楼结束时的楼层变量」：该楼自己有就用自己的，否则往前找最近一层。 */
  function resolveFloorVariables(messages, index) {
    const list = Array.isArray(messages) ? messages : [];
    if (!list.length) return {};
    const start = Math.max(0, Math.min(list.length - 1, Math.trunc(Number(index) || 0)));
    for (let i = start; i >= 0; i -= 1) {
      const vars = list[i] && list[i].variables;
      if (vars && typeof vars === 'object' && Object.keys(vars).length) {
        return JSON.parse(JSON.stringify(vars));
      }
    }
    return {};
  }

  /**
   * 应用一次消息编辑（就地修改 messages 里的目标消息）。
   *
   * options:
   *   messages  会话消息数组
   *   index     被编辑楼层下标
   *   content   编辑后的正文
   *   mode      'save' | 'regenerate'
   *
   * 返回：
   *   ok               找到并改成功了吗
   *   messages         同一个数组（已就地修改）
   *   message          被编辑的那条消息
   *   removedCount     被截断的后续楼层数（仅 regenerate + 用户消息）
   *   shouldRegenerate 是否应立刻重新生成
   *   variables        回滚后的楼层变量（删掉的楼层里的变量不会带回新生成）
   */
  function applyMessageEdit(options) {
    const opts = options || {};
    const messages = Array.isArray(opts.messages) ? opts.messages : [];
    const index = Math.trunc(Number(opts.index));
    const mode = opts.mode === 'regenerate' ? 'regenerate' : 'save';
    const content = String(opts.content === undefined || opts.content === null ? '' : opts.content);

    if (!Number.isFinite(index) || index < 0 || index >= messages.length) {
      return { ok: false, messages, message: null, removedCount: 0, shouldRegenerate: false, variables: {} };
    }

    const target = messages[index];
    if (!target || typeof target !== 'object') {
      return { ok: false, messages, message: null, removedCount: 0, shouldRegenerate: false, variables: {} };
    }

    target.content = content;
    if (Array.isArray(target.swipes) && target.swipes.length) {
      const swipeIdx = Math.max(0, Math.min(target.swipes.length - 1, Number(target.swipe_id) || 0));
      target.swipes[swipeIdx] = content;
    }

    // 只有「用户消息 + 重新生成」才截断；AI 消息的编辑只改文本
    const isUser = target.role === 'user';
    const shouldRegenerate = mode === 'regenerate' && isUser;
    let removedCount = 0;
    if (shouldRegenerate) {
      removedCount = Math.max(0, messages.length - (index + 1));
      if (removedCount) messages.splice(index + 1, removedCount);
    }

    return {
      ok: true,
      messages,
      message: target,
      removedCount,
      shouldRegenerate,
      // 被删楼层的变量随消息一起丢掉，回到编辑楼层的状态
      variables: resolveFloorVariables(messages, index),
    };
  }

  return {
    resolveFloorVariables,
    applyMessageEdit,
  };
});
