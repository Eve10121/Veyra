// 手机端返回键的内部导航栈：先关侧边栏，再回上一个面板。
// 纯状态逻辑，不碰 DOM，方便 Node 测试（app/tests/mobile_back.test.js）。
(() => {
  window.VeyraFeatures = window.VeyraFeatures || {};
  window.VeyraFeatures.mobileBack = function (ctx) {
    const { isRailOpen, closeRail, getPanel, setPanel } = ctx;
    const stack = [];

    function current() {
      return String(getPanel() || 'chat');
    }

    function notePanel(next, fromBack) {
      if (fromBack) return;
      const cur = current();
      if (next && next !== cur) {
        stack.push(cur);
        if (stack.length > 20) stack.shift();
      }
    }

    function handle() {
      // 第一优先级：侧边栏/抽屉开着，返回键先把它收起来，界面不变
      if (isRailOpen && isRailOpen()) {
        if (closeRail) closeRail();
        return true;
      }
      // 第二优先级：从哪个面板点进侧边栏，就退回哪个面板
      const cur = current();
      if (cur !== 'chat') {
        const prev = stack.pop() || 'chat';
        if (setPanel) setPanel(prev);
        return true;
      }
      return false; // 对话首页：交给原生退到后台/退出
    }

    return { notePanel, handle, stack: () => stack.slice() };
  };
})();
