/* Adaptive map/grid layout. Metadata, filters, and selection stay in app.js. */
(function (global) {
  'use strict';
  const EXEMPT_CLICK = '.photo-card, #mapPanel, #inspector, button, input, select, textarea, label, summary, a, dialog, [role="button"], [contenteditable="true"]';

  function nextScrollState(previous, input) {
    const next = {...previous};
    if (!input.enabled || !Number.isFinite(input.delta) || !input.delta) {
      next.down = 0; next.up = 0; return next;
    }
    if (next.lastTime && input.now - next.lastTime > 400) { next.down = 0; next.up = 0; }
    next.lastTime = input.now;
    if (input.delta > 0) {
      next.down = (next.down || 0) + Math.min(input.delta, 100); next.up = 0;
      if (!next.collapsed && next.down >= 120 && input.scrollTop > 4) {
        next.collapsed = true; next.down = 0;
      }
    } else {
      next.down = 0;
      if (next.collapsed && input.scrollTop <= 1) {
        next.up = (next.up || 0) + Math.min(-input.delta, 80);
        if (next.up >= 80) { next.collapsed = false; next.up = 0; }
      } else next.up = 0;
    }
    return next;
  }

  function shouldDismissPreview(target) {
    return !!target && typeof target.closest === 'function' && !target.closest(EXEMPT_CLICK);
  }

  function create(options) {
    const doc = options.document || document;
    const byId = id => doc.getElementById(id);
    const workspace = byId('reviewWorkspace'), panes = byId('mediaPanes'), photos = byId('photos');
    const divider = byId('mapDivider'), mapStage = byId('mapStage');
    let preferences = {ratio: .25, pinned: false, rich: false};
    let scroll = {collapsed: false, down: 0, up: 0, lastTime: 0};
    let dragging = null, pointer = null, touchY = null, resizeFrame = 0, mapResizeFrame = 0, isNarrow = false;
    const narrow = () => global.matchMedia('(max-width:760px)').matches;
    const snapshot = () => ({...preferences, ratio: Math.round(preferences.ratio * 1000) / 1000});
    const state = () => options.getState();
    const changed = () => options.onChange?.(snapshot());

    function anchor() {
      const rect = photos.getBoundingClientRect();
      const item = [...photos.querySelectorAll('.photo-card')].find(n => n.getBoundingClientRect().bottom > rect.top + 1);
      return item ? {id: item.dataset.id, offset: item.getBoundingClientRect().top - rect.top, top: photos.scrollTop} : {top: photos.scrollTop};
    }
    function restoreAnchor(saved) {
      if (!saved) return;
      const item = saved.id && [...photos.querySelectorAll('.photo-card')].find(n => n.dataset.id === saved.id);
      if (item) photos.scrollTop += item.getBoundingClientRect().top - photos.getBoundingClientRect().top - saved.offset;
      else photos.scrollTop = saved.top;
    }
    function height() {
      const available = panes.clientHeight || 520;
      // At least two useful media rows take precedence over an oversized map.
      const max = Math.max(112, Math.min(available * .65, available - 190));
      let preferred = available * preferences.ratio;
      const card = photos.querySelector('.photo-card');
      if (!preferences.pinned && !preferences.rich && card) {
        const toolbar = byId('galleryPanel').querySelector('.gallery-toolbar').offsetHeight;
        const heading = photos.querySelector('.gallery-period-heading,.gallery-day-heading')?.offsetHeight || 25;
        preferred = Math.min(preferred, available - toolbar - card.offsetHeight * 2 - heading - 56);
      }
      return Math.max(112, Math.min(max, preferred));
    }
    function apply() {
      const current = state(), before = anchor();
      const nextNarrow = narrow();
      if (nextNarrow !== isNarrow) scroll = {collapsed: false, down: 0, up: 0, lastTime: 0};
      isNarrow = nextNarrow;
      const collapsed = !isNarrow && current.view === 'map' && scroll.collapsed;
      workspace.classList.toggle('grid-focused', collapsed);
      workspace.classList.toggle('map-only', current.view === 'map-only');
      workspace.classList.toggle('media-details', preferences.rich);
      workspace.classList.toggle('compact-map', !isNarrow && height() < 230 && current.view === 'map');
      panes.style.setProperty('--map-height', height() + 'px');
      byId('pinMap').checked = preferences.pinned;
      byId('showMap').hidden = !collapsed;
      byId('toggleMediaDetails').textContent = preferences.rich ? 'Compact cards' : 'More details';
      byId('toggleMediaDetails').setAttribute('aria-pressed', String(preferences.rich));
      divider.setAttribute('aria-valuenow', String(Math.round(height())));
      divider.setAttribute('aria-valuemin', '112');
      divider.setAttribute('aria-valuemax', String(Math.round(Math.max(112, (panes.clientHeight || 520) * .65))));
      requestAnimationFrame(() => { restoreAnchor(before); options.onMapResize?.(); });
    }
    function setCollapsed(value) {
      if (scroll.collapsed === value) return;
      scroll = {...scroll, collapsed: value, down: 0, up: 0};
      apply(); changed();
    }
    function autoEnabled(event) {
      const current = state();
      return !narrow() && current.view === 'map' && !preferences.pinned && !current.mode &&
        !current.pending && !current.busy && !current.dirty && !dragging && !pointer?.selecting &&
        !event.ctrlKey && !event.shiftKey && !event.buttons && !(event.touches?.length > 1) && !doc.querySelector('dialog[open]') &&
        photos.scrollHeight > photos.clientHeight + 2;
    }
    function scrollIntent(delta, event) {
      const next = nextScrollState(scroll, {enabled: autoEnabled(event), delta, scrollTop: photos.scrollTop, now: Date.now()});
      const transition = next.collapsed !== scroll.collapsed;
      scroll = next;
      if (transition) { apply(); changed(); }
    }
    photos.addEventListener('wheel', event => scrollIntent(event.deltaY, event), {passive: true});
    photos.addEventListener('touchstart', event => { touchY = event.touches[0]?.clientY ?? null; }, {passive: true});
    photos.addEventListener('touchmove', event => {
      const y = event.touches[0]?.clientY;
      if (touchY != null && y != null) scrollIntent(touchY - y, event);
      touchY = y ?? null;
    }, {passive: true});

    byId('pinMap').addEventListener('change', event => {
      preferences.pinned = event.target.checked;
      if (preferences.pinned) scroll.collapsed = false;
      scroll.down = scroll.up = 0; apply(); changed();
    });
    byId('showMap').addEventListener('click', () => { setCollapsed(false); });
    byId('toggleMediaDetails').addEventListener('click', () => {
      preferences.rich = !preferences.rich; apply(); changed();
    });

    function resizeTo(pixels) {
      const available = panes.clientHeight || 520;
      const max = Math.max(112, Math.min(available * .65, available - 190));
      preferences.ratio = Math.max(112, Math.min(max, pixels)) / available;
      preferences.pinned = true; scroll.collapsed = false; apply();
    }
    divider.addEventListener('pointerdown', event => {
      if (event.button !== 0 || narrow() || state().view !== 'map') return;
      dragging = {id: event.pointerId, y: event.clientY, height: mapStage.getBoundingClientRect().height};
      divider.setPointerCapture(event.pointerId); workspace.classList.add('resizing-map'); event.preventDefault();
    });
    // Track on the document as well as capturing the pointer: moving quickly
    // into a media thumbnail must not leave the split stuck in a drag.
    doc.addEventListener('pointermove', event => {
      if (dragging && event.pointerId === dragging.id) resizeTo(dragging.height + event.clientY - dragging.y);
    }, true);
    function endDrag(event) {
      if (!dragging || (event && event.pointerId !== dragging.id)) return;
      dragging = null; workspace.classList.remove('resizing-map'); options.onMapResize?.(); changed();
    }
    doc.addEventListener('pointerup', endDrag, true); doc.addEventListener('pointercancel', endDrag, true);
    divider.addEventListener('lostpointercapture', endDrag);
    divider.addEventListener('keydown', event => {
      if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key) || narrow()) return;
      event.preventDefault();
      resizeTo(event.key === 'Home' ? 112 : event.key === 'End' ? panes.clientHeight * .6 : height() + (event.key === 'ArrowUp' ? -20 : 20));
      changed();
    });

    doc.addEventListener('pointerdown', event => {
      pointer = {x: event.clientX, y: event.clientY, selecting: !!event.target.closest?.('.photo-card') && event.buttons !== 0};
    }, true);
    doc.addEventListener('pointerup', () => { if (pointer) pointer.selecting = false; }, true);
    doc.addEventListener('pointercancel', () => { pointer = null; }, true);
    doc.addEventListener('click', event => {
      const current = state();
      if (!current.active || current.mode || dragging || doc.querySelector('dialog[open]')) return;
      if (pointer && Math.hypot(event.clientX - pointer.x, event.clientY - pointer.y) > 6) return;
      if (shouldDismissPreview(event.target)) options.onDismissPreview?.();
    });

    const resizeObserver = new ResizeObserver(() => {
      cancelAnimationFrame(resizeFrame);
      resizeFrame = requestAnimationFrame(() => apply());
    });
    resizeObserver.observe(panes);
    const mapObserver = new ResizeObserver(() => {
      cancelAnimationFrame(mapResizeFrame);
      mapResizeFrame = requestAnimationFrame(() => options.onMapResize?.());
    });
    mapObserver.observe(mapStage);
    return {
      snapshot,
      restore(value) {
        preferences = {ratio: .25, pinned: false, rich: false};
        if (value && typeof value.ratio === 'number' && Number.isFinite(value.ratio)) preferences.ratio = Math.max(.1, Math.min(.65, value.ratio));
        if (value) { preferences.pinned = value.pinned === true; preferences.rich = value.rich === true; }
        scroll = {collapsed: false, down: 0, up: 0, lastTime: 0}; apply();
      },
      syncView(value, explicit = false) {
        if (explicit || value !== 'map') scroll = {collapsed: false, down: 0, up: 0, lastTime: 0};
        apply();
      },
      expand() { setCollapsed(false); },
      update: apply,
      get autoCollapsed() { return scroll.collapsed; },
      destroy() { resizeObserver.disconnect(); mapObserver.disconnect(); cancelAnimationFrame(resizeFrame); cancelAnimationFrame(mapResizeFrame); }
    };
  }
  global.PhotoWorkspaceLayout = {create, nextScrollState, shouldDismissPreview};
})(globalThis);
