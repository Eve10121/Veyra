import React, { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { flushSync } from 'react-dom';
import { animate } from 'motion/mini';
import * as Toolbar from '@radix-ui/react-toolbar';
import * as Tooltip from '@radix-ui/react-tooltip';
import * as Dialog from '@radix-ui/react-dialog';
import { Dock, DockIcon } from './.cache/magicui/dock';
import { MagicCard } from './.cache/magicui/magic-card';

const help = {
  attach: '添加照片、截图或文档',
  tasks: '查看正在进行的任务和委托',
  sessions: '新建会话或回到历史对话',
  search: '搜索伙伴和剧场中的页面',
  'theater-chat': '回到当前故事',
  'theater-cards': '查找、导入或编辑角色卡',
  'theater-lorebooks': '查看和管理世界书词条',
  'theater-settings': '模型、预设和剧场偏好',
};

function useMouseMotion() {
  const [allowed, setAllowed] = useState(false);
  useEffect(() => {
    const query = matchMedia('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)');
    const sync = () => setAllowed(query.matches);
    sync();
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, []);
  return allowed;
}

// The icon springs inside a fixed grid cell. Its hit area and caption never move.
function Shortcuts({ items, current, offline, activate }) {
  const motionAllowed = useMouseMotion();
  return <Tooltip.Provider delayDuration={420} skipDelayDuration={200}>
    <Toolbar.Root aria-label={offline ? '剧场页面' : '对话快捷操作'} asChild>
      <Dock className="vd-dock" iconDistance={106} iconSize={offline ? 28 : 40}
        iconMagnification={offline ? 35 : 51} disableMagnification={!motionAllowed}>
        {items.map(({ id, title, icon }) =>
          <DockIcon className="vd-slot" key={id} style={{ padding: 0 }}>
            <Tooltip.Root>
              <Tooltip.Trigger asChild>
                <Toolbar.Button className="vd-button" type="button" aria-label={title}
                  data-welcome={offline ? undefined : id} data-action={id}
                  aria-current={current === id ? 'page' : undefined}
                  onClick={() => activate(id)}>
                  <span className="vd-icon" aria-hidden="true">
                    <svg viewBox="0 0 24 24">{icon}</svg>
                  </span>
                  <span className="vd-label">{title}</span>
                </Toolbar.Button>
              </Tooltip.Trigger>
              <Tooltip.Portal>
                <Tooltip.Content className="vd-tip" side={offline ? 'top' : 'bottom'} sideOffset={10} collisionPadding={8}>
                  {help[id]}<Tooltip.Arrow className="vd-arrow" />
                </Tooltip.Content>
              </Tooltip.Portal>
            </Tooltip.Root>
          </DockIcon>
        )}
      </Dock>
    </Toolbar.Root>
  </Tooltip.Provider>;
}

// Source icons are the existing, static Veyra SVGs. No message or character HTML is mounted.
function readIcon(button) {
  return Array.from(button.querySelectorAll('svg path,svg circle'), (el, i) =>
    el.localName === 'circle'
      ? <circle key={i} cx={el.getAttribute('cx')} cy={el.getAttribute('cy')} r={el.getAttribute('r')} />
      : <path key={i} d={el.getAttribute('d')} />);
}

function mountDock({ container, buttons, offline, current, activate }) {
  const items = buttons.map(button => ({
    id: offline ? button.dataset.tab : button.dataset.welcome,
    title: button.textContent.trim(),
    icon: readIcon(button),
  }));
  if (!offline) items.push({
    id: 'search', title: '快速查找',
    icon: <><circle cx="10" cy="10" r="7"/><path d="m15.5 15.5 5 5"/></>,
  });
  const host = document.createElement('div');
  host.className = offline ? 'vd-host vd-theater' : 'vd-host vd-start';
  if (offline) container.append(host);
  else container.after(host);
  const root = createRoot(host);
  const render = selected => root.render(<Shortcuts items={items} offline={offline}
    current={selected} activate={activate} />);
  render(current);
  return render;
}

function Choice({ type, name, detail, children, onPick }) {
  return <MagicCard className="vd-card" gradientFrom="var(--accent)" gradientTo="var(--ui-border)"
    gradientColor="var(--accent)" gradientSize={165} gradientOpacity={0.12}>
    <button type="button" className="vd-choice" aria-label={name} onClick={() => onPick(type)}>
      <span className="vd-icon"><svg viewBox="0 0 24 24" aria-hidden="true">{children}</svg></span>
      <strong>{name}</strong><small>{detail}</small>
    </button>
  </MagicCard>;
}

function AttachmentDialog({ open, onClose, origin, pick }) {
  const choose = type => {
    onClose();
    // Stay in the trusted click handler, including on WebView.
    pick(type);
  };
  return <Dialog.Root open={open} onOpenChange={next => { if (!next) onClose(); }}>
    <Dialog.Portal>
      <Dialog.Overlay className="vd-shade"/>
      <Dialog.Content className="vd-sheet" onCloseAutoFocus={event => {
        event.preventDefault();
        if (origin?.isConnected && !document.querySelector('dialog[open]')) origin.focus({ preventScroll: true });
      }}>
        <Dialog.Title>添加附件</Dialog.Title>
        <Dialog.Description>一次最多 4 个附件，照片和文档可以一起发送。</Dialog.Description>
        <div className="vd-choices">
          <Choice type="image" name="照片" detail="每张最多 5 MB" onPick={choose}>
            <rect x="3" y="3" width="18" height="18" rx="4"/><circle cx="9" cy="9" r="2"/>
            <path d="m4 18 5-5 3 3 4-5 5 5"/>
          </Choice>
          <Choice type="doc" name="文档" detail="每个最多 20 MB" onPick={choose}>
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Zm0 0v6h6M8 13h8m-8 4h6"/>
          </Choice>
        </div>
        <Dialog.Close className="vd-cancel">取消</Dialog.Close>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

let picker;
let closeCurrent;
function openAttachments(origin, pick) {
  if (closeCurrent) return;
  if (!picker) picker = createRoot(document.body.appendChild(document.createElement('div')));
  const render = open => picker.render(<AttachmentDialog open={open} origin={origin} pick={pick} onClose={closeAttachments} />);
  closeCurrent = () => render(false);
  flushSync(() => render(true));
}
function closeAttachments() {
  if (!closeCurrent) return false;
  const dismiss = closeCurrent;
  closeCurrent = null;
  dismiss();
  return true;
}

// Keep resizing synchronous. Only the search dialog needs an entrance transition.
function revealSearch(dialog) {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  animate(dialog, { opacity: [0, 1], transform: ['translateY(-6px)', 'translateY(0)'] },
    { duration: 0.16, ease: [0.22, 1, 0.36, 1] });
}

// Older Android WebViews should keep one usable native toolbar.
if (CSS.supports('selector(:has(*))') && CSS.supports('width', '1cqw') && CSS.supports('translate', '0 -50%')) {
  window.VeyraControls = { mountDock, openAttachments, closeAttachments, revealSearch };
  document.dispatchEvent(new Event('veyra:controls-ready'));
}
