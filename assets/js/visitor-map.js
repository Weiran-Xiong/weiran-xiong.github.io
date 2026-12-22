(() => {
  const surface = document.querySelector('#visitor-map .map-surface');
  if (!surface) return;
  const image = surface.querySelector('img');
  const viewport = surface.querySelector('.map-window');
  const geo = surface.querySelector('.map-geo');
  const controls = surface.querySelector('.map-controls');
  const hint = surface.querySelector('.map-hint');
  const [plus, minus, reset] = controls.querySelectorAll('button');

  async function enhance() {
    const response = await fetch(image.currentSrc || image.src, {referrerPolicy: 'no-referrer'});
    if (!response.ok) return;
    const doc = new DOMParser().parseFromString(await response.text(), 'image/svg+xml');
    const box = doc.documentElement.viewBox?.baseVal;
    if (!box?.width || !box.height) return;

    // The generated background uses hundredths of a map unit. Copy geometry only.
    const paths = ['land', 'borders'].map(id => doc.getElementById(id)?.getAttribute('d'));
    if (paths.some(d => !d || !/^[Mlz0-9 .-]+$/.test(d))) return;
    geo.querySelectorAll('path').forEach((path, i) => path.setAttribute('d', paths[i]));

    const world = box.width;
    const top = Number(doc.getElementById('geography')?.getAttribute('data-top'));
    if (!(top > box.y && top + world / 2 <= box.y + box.height)) return;
    const cities = [];
    for (const dot of doc.querySelectorAll('circle')) {
      const name = dot.querySelector('title')?.textContent.trim();
      const x = Number(dot.getAttribute('cx'));
      const y = Number(dot.getAttribute('cy'));
      const r = Number(dot.getAttribute('r'));
      if (!name || !(x >= 0 && x <= world && y >= top && y <= top + world / 2 && r > 0 && r < 20)) continue;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'map-city';
      button.setAttribute('aria-label', name);
      const city = {name, x, y, r, button};
      cities.push(city);
      button.addEventListener('focus', () => show(city));
      button.addEventListener('blur', hide);
      viewport.appendChild(button);
    }
    if (!cities.length) return;

    // The SVG remains the fallback if the scheduled export is old or unavailable.
    const stats = doc.getElementById('statistics');
    if (!stats) return;
    const labels = stats.querySelectorAll('.caption');
    const values = stats.querySelectorAll('.value');
    if (labels.length !== 3 || values.length !== labels.length) return;
    const bar = surface.querySelector('.map-stats');
    labels.forEach((label, i) => {
      const item = document.createElement('div');
      const number = document.createElement('strong');
      const caption = document.createElement('span');
      number.textContent = values[i].textContent;
      caption.textContent = label.textContent;
      item.append(number, caption);
      bar.appendChild(item);
    });
    const meta = surface.querySelector('.map-meta');
    meta.querySelector('.map-note').textContent = stats.querySelector('.note')?.textContent || '';
    meta.querySelector('time').dateTime = stats.getAttribute('data-updated');
    meta.querySelector('time').textContent = stats.querySelector('.updated').textContent;
    surface.querySelector('.map-static').hidden = true;
    bar.hidden = meta.hidden = viewport.hidden = controls.hidden = false;
    const limit = 128;
    const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
    let zoom = 1, left = 0, north = top, active, drag;
    const pixels = () => viewport.getBoundingClientRect().width * zoom / world;
    const distance = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
    function nearby(city) {
      const radius = Math.min(16, 8 / pixels());
      return cities.filter(other => distance(city, other) < radius);
    }

    function hide() {
      active?.button.classList.remove('is-active');
      viewport.classList.remove('over-city');
      active = null;
      hint.hidden = true;
    }

    function show(city, group = []) {
      if (!city) return hide();
      if (city === active && hint.dataset.group === String(group.length)) return;
      hide();
      active = city;
      city.button.classList.add('is-active');
      viewport.classList.add('over-city');
      hint.dataset.group = String(group.length);
      // Keep each city with its country, even in groups crossing a border.
      const labels = group.length > 1 ? group.slice(0, 3).map(c => c.name) : [city.name];
      if (group.length > 3) {
        if (!labels.includes(city.name)) labels[2] = city.name;
        labels.push('…');
      }
      hint.textContent = labels.join('\n');
      hint.hidden = false;
      const half = hint.offsetWidth / 2;
      const x = (city.x - left) * pixels(), y = (city.y - north) * pixels();
      const blocked = zoom > 1 && cities.some(other => {
        const dy = (city.y - other.y) * pixels();
        return dy > 6 && dy < hint.offsetHeight + 17 && Math.abs(city.x - other.x) * pixels() < half + 5;
      });
      const side = (blocked || y < hint.offsetHeight + 14) &&
        y + hint.offsetHeight + 14 >= viewport.clientHeight;
      const labelX = side ? x + (x > viewport.clientWidth / 2 ? -1 : 1) * (half + 20) : x;
      hint.classList.toggle('below', !side && (y < hint.offsetHeight + 14 || blocked));
      hint.classList.toggle('beside', side);
      hint.style.left = clamp(labelX, half, viewport.clientWidth - half) + 'px';
      const halfHeight = hint.offsetHeight / 2;
      const labelY = side ? clamp(y, halfHeight, viewport.clientHeight - halfHeight) : y;
      hint.style.top = labelY + 'px';
    }

    function draw() {
      hide();
      const w = world / zoom;
      left = clamp(left, 0, world - w);
      north = clamp(north, top, top + (world - w) / 2);
      geo.setAttribute('viewBox', [left, north, w, w / 2].map(n => n * 100).join(' '));
      const size = clamp(viewport.clientWidth / 716, .8, 1) * (zoom === 1 ? 1 : 1.6);
      for (const {button, x, y, r} of cities) {
        button.hidden = x < left || x > left + w || y < north || y > north + w / 2;
        if (button.hidden) continue;
        button.style.left = (x - left) * 100 / w + '%';
        button.style.top = (y - north) * 200 / w + '%';
        button.style.setProperty('--diameter', r * size + 'px');
      }
      viewport.classList.toggle('zoomed', zoom > 1);
      plus.disabled = zoom >= limit;
      minus.disabled = reset.disabled = zoom === 1;
    }

    function zoomAt(value, x = .5, y = .5) {
      const next = clamp(value, 1, limit);
      left += x * world * (1 / zoom - 1 / next);
      north += y * world / 2 * (1 / zoom - 1 / next);
      zoom = next;
      draw();
    }

    function inspect(city) {
      const group = nearby(city);
      if (group.length === 1 && zoom > 1) return show(city);
      // Resolve dense groups in screen pixels without changing the geographic centers.
      let level = 5;
      for (const a of group) {
        for (const b of group) {
          if (a !== b) level = Math.max(level, 26 * world / (distance(a, b) * viewport.clientWidth));
        }
      }
      zoom = clamp(level, zoom, limit);
      const center = axis => {
        const values = group.map(c => c[axis]);
        return (Math.min(...values) + Math.max(...values)) / 2;
      };
      left = center('x') - world / (2 * zoom);
      north = center('y') - world / (4 * zoom);
      draw();
      show(city);
    }

    function nearest(event) {
      const box = viewport.getBoundingClientRect();
      const unit = pixels();
      const point = {x: left + (event.clientX - box.left) / unit, y: north + (event.clientY - box.top) / unit};
      let best = (event.pointerType === 'touch' ? 17 : 9) / unit;
      let result;
      for (const city of cities) {
        if (city.button.hidden) continue;
        const d = distance(city, point);
        if (d < best) {
          best = d;
          result = city;
        }
      }
      return result;
    }

    plus.onclick = () => zoomAt(zoom * 2);
    minus.onclick = () => zoomAt(zoom / 2);
    reset.onclick = () => zoomAt(1);
    viewport.addEventListener('wheel', event => {
      if (zoom === 1 || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      const box = viewport.getBoundingClientRect();
      zoomAt(zoom * (event.deltaY < 0 ? 1.4 : 1 / 1.4),
             (event.clientX - box.left) / box.width, (event.clientY - box.top) / box.height);
    }, {passive: false});

    viewport.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0) return;
      drag = {id: event.pointerId, x: event.clientX, y: event.clientY, left, north};
      viewport.setPointerCapture(event.pointerId);
    });
    viewport.addEventListener('pointermove', event => {
      if (drag) {
        if (drag.id !== event.pointerId) return;
        const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
        if (Math.hypot(dx, dy) < 4 && !drag.moved) return;
        drag.moved = true;
        if (zoom === 1) return;
        viewport.classList.add('dragging');
        left = drag.left - dx / pixels();
        north = drag.north - dy / pixels();
        draw();
      } else if (event.pointerType !== 'touch') {
        const city = nearest(event);
        show(city, city ? nearby(city) : []);
      }
    });
    viewport.addEventListener('pointerup', event => {
      if (drag?.id !== event.pointerId) return;
      const city = !drag.moved && nearest(event);
      if (city) inspect(city);
      else hide();
    });
    viewport.addEventListener('lostpointercapture', event => {
      if (drag?.id !== event.pointerId) return;
      drag = null;
      viewport.classList.remove('dragging');
    });
    viewport.addEventListener('pointerleave', event => {
      if (event.pointerType !== 'touch') hide();
    });
    viewport.addEventListener('click', event => {
      if (event.detail !== 0) return;
      const city = cities.find(c => c.button === event.target);
      if (city) inspect(city);
    });
    document.addEventListener('pointerdown', event => {
      if (!viewport.contains(event.target)) hide();
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && (active || surface.contains(document.activeElement))) zoomAt(1);
    });
    window.addEventListener('resize', draw);
    draw();
  }

  const start = () => enhance().catch(() => {
    surface.querySelector('.map-static').hidden = false;
    surface.querySelector('.map-stats').hidden = surface.querySelector('.map-meta').hidden = true;
    viewport.hidden = controls.hidden = true;
  });
  if (image.complete && image.naturalWidth) start();
  else image.addEventListener('load', start, {once: true});
})();
