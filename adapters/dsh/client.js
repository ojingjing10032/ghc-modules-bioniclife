// ghc-modules-bioniclife 的界面壳：DSH 只负责在设置/主页面槽位嵌入统一 HTML 管理页。
// 管理页源码在 core/index.html，由 adapters/dsh/index.js 通过 DSH webServer 同源代理核心 /ui；
// 其他宿主可复用同一份 HTML 与 /api/ghc-life-admin 接口，不再各写一套 UI。
window.__ModuleLoader__.load({
  id: 'ghc-modules-bioniclife',
  factory: (require) => {
    const React = require('react');
    const h = React.createElement;
    const UI_ROUTE = '/ghc-life-admin-ui';

    function GhcLifeAdminFrame(props) {
      const surface = !!(props && props.surface === 'page');
      const backToConversation = props && props.backToConversation;
      const frameStyle = surface
        ? { display: 'flex', flexDirection: 'column', flex: '1 1 0', minHeight: 0, width: '100%', height: '100%' }
        : { display: 'flex', flexDirection: 'column', width: '100%', height: 'calc(100vh - 220px)', minHeight: '520px' };
      const bar = surface ? h('div', {
        style: {
          display: 'flex',
          alignItems: 'center',
          padding: '8px 14px',
          borderBottom: '1px solid var(--dsw-alias-border-l2, #e4e9ef)',
          background: 'var(--dsw-alias-bg-layer-1, #fff)',
          flex: 'none',
        },
      }, h('button', {
        type: 'button',
        onClick: () => {
          if (typeof backToConversation === 'function') backToConversation();
        },
        style: {
          appearance: 'none',
          border: '1px solid var(--dsw-alias-border-l2, #e4e9ef)',
          background: 'var(--dsw-alias-bg-layer-1, #fff)',
          color: 'var(--dsw-alias-label-primary, #1f2328)',
          borderRadius: '999px',
          padding: '6px 14px',
          fontSize: '13px',
          fontWeight: 600,
          cursor: 'pointer',
        },
      }, '← 返回会话')) : null;
      return h('div', { className: 'ghc-life-admin-frame', style: frameStyle },
        bar,
        h('iframe', {
          src: UI_ROUTE,
          title: '生命服务 · 身体管理',
          style: {
            flex: '1 1 0',
            width: '100%',
            height: '100%',
            minHeight: 0,
            border: 0,
            background: 'transparent',
            display: 'block',
          },
        }));
    }

    var module = { exports: {} };
    var exports = module.exports;
    const inject = ['slots'];
    const PANEL_ID = 'ghc-modules-bioniclife';
    function LifePanelIcon(props) {
      const size = typeof props.size === 'number' && props.size > 0 ? props.size : 16;
      return h('svg', { width: size, height: size, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.8, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': 'true' },
        h('path', { d: 'M12 20.3s-7.3-4.5-7.3-10.1a4.2 4.2 0 0 1 7.3-2.8 4.2 4.2 0 0 1 7.3 2.8c0 5.6-7.3 10.1-7.3 10.1z' }),
        h('path', { d: 'M8.5 11.6h2.1l1.1-1.9 1.6 3.6 1.1-1.7h1.6' }));
    }
    function apply(ctx) {
      ctx.slots.inject('settings.section', () => ctx.slots.register({
        name: 'settings.section',
        id: PANEL_ID,
        order: 118,
        label: () => '生命服务',
        inject: () => ({}),
      }, GhcLifeAdminFrame));
      const backToConversation = () => {
        let layout = null;
        try { layout = typeof ctx.get === 'function' ? ctx.get('layout') : null; } catch { layout = null; }
        if (layout && typeof layout.selectPanel === 'function') layout.selectPanel(null);
      };
      ctx.slots.inject('sidebar.panellist', () => ctx.slots.register({
        name: 'sidebar.panellist',
        id: PANEL_ID,
        order: 20,
        label: () => '生命服务',
      }, LifePanelIcon));
      ctx.slots.inject('main', () => ctx.slots.register({
        name: 'main',
        key: PANEL_ID,
        inject: () => ({ surface: 'page', backToConversation }),
      }, GhcLifeAdminFrame));
    }
    exports.apply = apply;
    exports.inject = inject;
    exports.GhcLifeAdminFrame = GhcLifeAdminFrame;
    return module.exports;
  },
});
