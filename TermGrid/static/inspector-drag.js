function inspectorDrag(handle, drop, track = () => {}) {
  let start, moving = false;
  handle.style.touchAction = 'none';
  handle.style.cursor = 'grab';
  handle.onpointerdown = event => {
    if (!event.isPrimary || event.button !== 0) return;
    moving = false;
    start = event;
    handle.setPointerCapture(event.pointerId);
  };
  handle.onpointermove = event => {
    if (event.pointerId !== start?.pointerId) return;
    if (!moving && Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) < 8) return;
    moving = true;
    handle.style.cursor = 'grabbing';
    track('drag');
  };
  function finish(event) {
    if (event.pointerId !== start?.pointerId) return;
    start = null;
    handle.style.cursor = 'grab';
    if (!moving) return;
    if (event.type === 'pointerup') drop(event);
    else track('cancel');
  }
  handle.onpointerup = handle.onlostpointercapture = handle.onpointercancel = finish;
  window.addEventListener('keydown', event => {
    if (start && event.key === 'Escape') handle.releasePointerCapture(start.pointerId);
  });
  window.addEventListener('click', event => {
    if (moving && event.detail && handle.contains(event.target)) event.stopImmediatePropagation();
  }, true);
}
