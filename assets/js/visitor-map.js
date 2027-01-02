(() => {
  // The archive uses degrees of latitude. Project every layer into the same
  // Miller cylindrical space, with an overview from 84° N to about 58° S.
  const k = .8 * Math.PI / 180;
  const miller = lat => Math.asinh(Math.tan(k * lat)) / k;
  const latitude = y => Math.atan(Math.sinh(k * y)) / k;
  const overviewNorth = miller(84);

  // build.py's segment() encodes absolute M, relative l pairs and optional z
  // in hundredths of an SVG unit. Reproject each vertex once at load time.
  function projectPath(data, projectY) {
    const path = new Path2D();
    for (const shape of data.split('M').slice(1)) {
      const coords = shape.match(/-?\d+/g);
      let x = Number(coords[0]), y = Number(coords[1]);
      path.moveTo(x / 100, projectY(y / 100));
      for (let i = 2; i < coords.length; i += 2) {
        x += Number(coords[i]);
        y += Number(coords[i+1]);
        path.lineTo(x / 100, projectY(y / 100));
      }
      if (shape.endsWith('z')) path.closePath();
    }
    return path;
  }

  function visitorAtlas(canvas, paths, world, top, cities, assetRoot, projectY) {
    const ctx = canvas.getContext('2d', {alpha: false});
    if (!ctx) throw new Error('Canvas unavailable');
    const [land, borders] = paths.map(data => projectPath(data, projectY));
    const assets = new Map();
    const tileFolder = 'regions-d3385d47576b/';
    const tiles = new Map(), terrainImages = new Map();
    let previousLayers = [];
    const base = {rivers: [], lakes: [], countries: []};
    const extra = {rivers: [], lakes: [], lines: [], labels: [], places: []};
    const oceanNames = [
      [-146, 5, 'North Pacific Ocean', 1], [-39, 32, 'North Atlantic Ocean', 1],
      [-17, -28, 'South Atlantic Ocean', 1], [78, -26, 'Indian Ocean', 1],
      [-120, -32, 'South Pacific Ocean', 1], [30, 82, 'Arctic Ocean', 1],
      [161, 21, 'Pacific Ocean', 2], [57, 14, 'Arabian Sea', 3],
      [114.8, 14, 'South China Sea', 5], [125.5, 28, 'East China Sea', 6],
      [87, 13, 'Bay of Bengal', 4], [-88, 24.3, 'Gulf of Mexico', 4],
      [17.8, 34.8, 'Mediterranean Sea', 4], [-74.3, 15, 'Caribbean Sea', 4],
      [34, 43, 'Black Sea', 6], [122.7, 34.9, 'Yellow Sea', 9],
      [134, 40.8, 'Sea of Japan', 8], [-85, 59, 'Hudson Bay', 3],
    ];
    for (const row of oceanNames) row[1] = miller(row[1]);
    let scene, frame, settleTimer;

    function refresh() {
      if (!frame && scene) frame = requestAnimationFrame(paint);
    }

    // Keep only the most recently used offscreen tiles. A wide viewport can
    // span more than the normal limit, so never evict a visible cell.
    function trim(cache, limit, visible, release) {
      for (const [key, entry] of cache) {
        if (cache.size <= limit) break;
        if (visible.has(key)) continue;
        cache.delete(key);
        release(entry);
      }
    }

    function touch(cache, key, entry) {
      cache.delete(key);
      cache.set(key, entry);
    }

    function texture(name, terrain = false) {
      const cache = terrain ? terrainImages : assets;
      let image = cache.get(name);
      if (!image || (image.retryAt && Date.now() >= image.retryAt)) {
        image = new Image();
        image.decoding = 'async';
        if (terrain) image.fetchPriority = 'low';
        image.onload = refresh;
        image.onerror = () => { image.retryAt = Date.now() + 10000; };
        image.src = assetRoot + name + '.webp';
      }
      touch(cache, name, image);
      return image.naturalWidth ? image : null;
    }

    function releaseImage(image) {
      image.onload = image.onerror = null;
      image.removeAttribute('src');
    }

    // Store bounding boxes once to skip offscreen segments while dragging.
    function line(coords, start) {
      let west = 180, east = -180, south = Infinity, north = -Infinity;
      for (let i = start; i < coords.length; i += 2) {
        west = Math.min(west, coords[i]);
        east = Math.max(east, coords[i]);
        coords[i+1] = miller(coords[i+1]);
        south = Math.min(south, coords[i+1]);
        north = Math.max(north, coords[i+1]);
      }
      return {west, east, south, north, coords, start, level: start ? coords[0] : 1};
    }

    async function loadOverview() {
      try {
        const response = await fetch(assetRoot + 'world.json');
        if (!response.ok) throw new Error('Map overview unavailable');
        const data = await response.json();
        for (const key of ['lakes', 'rivers']) {
          base[key] = data[key].map(item => line(item, 1));
        }
        for (const row of data.countries) row[1] = miller(row[1]);
        base.countries = data.countries;
        refresh();
      } catch (error) {
        console.warn('Could not load map overview', error);
      }
    }

    loadOverview();

    // Only static tiles have content-versioned URLs. Keep the live visitor
    // SVG and the overview on their normal HTTP revalidation schedule.
    async function loadTile(key, entry, priority, retry) {
      try {
        const response = await fetch(assetRoot + tileFolder + key + '.json', {
          cache: retry ? 'reload' : 'force-cache', priority, signal: entry.controller.signal
        });
        if (!response.ok) throw new Error('Map tile unavailable');
        const data = await response.json();
        if (tiles.get(key) !== entry) return;
        for (const [kind, features] of Object.entries(data)) {
          for (const item of features) {
            const row = item[1];
            if (kind === 'labels' || kind === 'places') row[1] = miller(row[1]);
            else item[1] = line(row, kind === 'lines' ? 0 : 1);
          }
        }
        entry.data = data;
      } catch (error) {
        if (entry.controller.signal.aborted) return;
        entry.retryAt = Date.now() + 5000;
        console.warn('Could not load map tile', key, error);
      }
      // An offscreen or failed request must not replace the current view.
      if (tiles.get(key) === entry) refresh();
    }

    function tile(key, request, priority) {
      let entry = tiles.get(key);
      if (request && (!entry || Date.now() >= entry.retryAt)) {
        const retry = Boolean(entry);
        entry = {controller: new AbortController()};
        tiles.set(key, entry);
        loadTile(key, entry, priority, retry);
      }
      if (entry) touch(tiles, key, entry);
      return entry;
    }

    // A feature crossing a tile edge has the same index in both tiles.
    // Merge only when the visible data changes, preserving label priority.
    function mergeTiles(layers) {
      if (layers.length === previousLayers.length &&
          layers.every((layer, i) => layer === previousLayers[i])) return;
      previousLayers = layers;
      for (const kind of Object.keys(extra)) {
        const byIndex = new Map();
        for (const layer of layers) {
          if (layer[kind]) for (const [id, row] of layer[kind]) byIndex.set(id, row);
        }
        extra[kind] = Array.from(byIndex.keys()).sort((a, b) => a - b).map(id => byIndex.get(id));
      }
    }

    function cellsInView(west, east, south, north) {
      const cells = [];
      for (let y = 0; y < 3; y++) {
        const upper = 90 - y * 60;
        if (miller(upper) <= south || miller(upper - 60) >= north) continue;
        for (let x = 0; x < 6; x++) {
          const left = x * 60 - 180;
          if (left >= east || left + 60 <= west) continue;
          cells.push({id: x + '-' + y, x, upper});
        }
      }
      return cells;
    }

    function regions(cells, scale, ready) {
      const visible = new Set(), layers = [];
      const show = scale >= 2.6;
      const admin = cells.map(({id}) => {
        const key = 'admin-' + id;
        visible.add(key);
        const entry = tile(key, ready, show ? 'high' : 'low');
        if (show && entry?.data) layers.push(entry.data);
        return entry;
      });
      // Each cell can display its detail even if a neighboring tile is slow.
      if (show) {
        for (const [i, {id}] of cells.entries()) {
          const key = 'detail-' + id;
          visible.add(key);
          const entry = tile(key, ready && (admin[i]?.data || admin[i]?.retryAt), 'low');
          if (entry?.data) layers.push(entry.data);
        }
      }
      trim(tiles, 12, visible, entry => entry.controller.abort());
      mergeTiles(layers);
    }

    function paint() {
      frame = 0;
      const {left, north, zoom} = scene;
      const width = canvas.clientWidth;
      if (!width) return;
      const height = width / 2;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const resolution = Math.round(width * dpr);
      if (canvas.width !== resolution || canvas.height !== Math.round(resolution / 2)) {
        canvas.width = resolution;
        canvas.height = Math.round(resolution / 2);
      }
      const unit = width * zoom / world;
      const dx = -left * unit, dy = (top - north) * unit;
      const span = width * zoom, deg = span / 360;
      const west = -180 - dx / deg, east = west + 360 / zoom;
      const latTop = overviewNorth + dy / deg, south = latTop - 180 / zoom;
      const scale = span / 1000;
      const density = Math.max(1, scale);
      const compact = width < 600;
      const screen = () => ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const projected = () => ctx.setTransform(dpr * unit, 0, 0, dpr * unit,
                                               dx * dpr, (dy - top * unit) * dpr);
      const geographic = () => ctx.setTransform(deg * dpr, 0, 0, -deg * dpr,
                                                -west * deg * dpr, latTop * deg * dpr);
      const cells = scale > 2.3 ? cellsInView(west, east, south, latTop) : [];
      // At the first zoom, warm the center of the next boundary-level view.
      // A short delay avoids downloading intermediate views during a drag.
      let regionCells = cells;
      if (zoom > 1 && scale < 2.6) {
        const lon = (west + east) / 2, y = (latTop + south) / 2;
        const nextZoom = 2 ** Math.ceil(Math.log2(2600 / width));
        const half = 180 / nextZoom;
        regionCells = cellsInView(lon - half, lon + half, y - half / 2, y + half / 2);
      }
      regions(regionCells, scale, !settleTimer);

      // Warp only visible bands of the original latitude-linear relief grids.
      // Adjacent bands share device-pixel edges so seams do not appear on zoom.
      function terrain(image, x, upper, degrees, lonSpan) {
        if (!image) return;
        const yAt = lat => Math.round((latTop - miller(lat)) * deg * dpr);
        const source = y => Math.max(0, Math.min(image.height,
          (upper - latitude(latTop - y / (deg * dpr))) * image.height / degrees));
        const end = Math.min(canvas.height, yAt(upper - degrees));
        let y = Math.max(0, yAt(upper)), sy = source(y);
        const step = Math.max(2, Math.round(5 * dpr));
        while (y < end) {
          const next = Math.min(end, y + step);
          const sn = source(next);
          ctx.drawImage(image, 0, sy, image.width, sn - sy,
                        x, y / dpr, lonSpan * deg, (next - y) / dpr);
          y = next;
          sy = sn;
        }
      }

      screen();
      ctx.fillStyle = '#92d8ea';
      ctx.fillRect(0, 0, width, height);
      terrain(texture('ocean'), dx, 90, 180, 360);

      ctx.save();
      projected();
      ctx.clip(land, 'evenodd');
      screen();
      ctx.fillStyle = '#cde7c2';
      ctx.fillRect(0, 0, width, height);
      terrain(texture('relief'), dx, 90, 180, 360);
      const visibleImages = new Set();
      for (const {id, x, upper} of cells) {
        const key = 'terrain-' + id;
        visibleImages.add(key);
        if (!settleTimer || terrainImages.has(key)) {
          terrain(texture(key, true), dx + x * 60 * deg, upper, 60, 60);
        }
      }
      trim(terrainImages, 6, visibleImages, releaseImage);
      ctx.restore();

      function trace(segments, closed) {
        for (const b of segments) {
          if (b.level > density || b.east < west || b.west > east || b.south > latTop || b.north < south) continue;
          const a = b.coords;
          ctx.moveTo(a[b.start], a[b.start+1]);
          for (let i = b.start + 2; i < a.length; i += 2) ctx.lineTo(a[i], a[i+1]);
          if (closed) ctx.closePath();
        }
      }

      geographic();
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.beginPath();
      trace(base.rivers, false);
      trace(extra.rivers, false);
      ctx.lineWidth = Math.min(1.45, .48 + scale * .063) / deg;
      ctx.strokeStyle = '#6bbbdac7';
      ctx.stroke();
      ctx.beginPath();
      trace(base.lakes, true);
      trace(extra.lakes, true);
      ctx.fillStyle = '#91d6e9';
      ctx.fill();
      if (scale >= 2.6) {
        ctx.beginPath();
        trace(extra.lines, false);
        ctx.lineWidth = (scale < 5 ? .6 : .95) / deg;
        ctx.setLineDash([3.2 / deg, 2.25 / deg]);
        ctx.strokeStyle = scale < 4 ? '#66797383' : '#687971cc';
        ctx.stroke();
        ctx.setLineDash([]);
      }

      projected();
      ctx.lineWidth = (scale > 2 ? .7 : .38) / unit;
      ctx.strokeStyle = '#469fa57d';
      ctx.stroke(land);
      ctx.lineWidth = (scale > 2 ? 1.35 : .78) / unit;
      ctx.strokeStyle = scale > 2 ? '#74847d' : '#80908bc9';
      ctx.stroke(borders);

      // Labels are sized in screen pixels. Give markers and controls priority.
      screen();
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      const occupied = [[0, height - 44, 114, height]];
      for (const c of cities) {
        const x = dx + c.x * unit, y = dy + (c.y - top) * unit;
        if (x < 0 || y < 0 || x > width || y > height) continue;
        const pad = zoom === 1 ? (compact ? 4 : 5) : 7;
        occupied.push([x - pad, y - pad, x + pad, y + pad]);
      }
      const placed = new Set();
      function label(lon, lat, name, kind, fontSize) {
        const anchor = (lon - west) * deg, y = (latTop - lat) * deg;
        if (anchor < 0 || anchor > width || y < 0 || y > height) return;
        const country = kind === 'country', water = kind === 'ocean', place = kind === 'place';
        ctx.font = (water ? 'italic ' : '') + (country ? '600 ' : '400 ') + fontSize + 'px Arial, sans-serif';
        const us = name === 'United States' || name === 'USA';
        const half = ctx.measureText(name).width / 2 + (us ? .5 : compact ? 1.5 : 3);
        const h = fontSize * .59 + .6;
        const key = name.toLowerCase();
        if (!water && placed.has(key)) return;
        const shifts = us ? [[0, 0], [-2, 0], [2, 0], [0, -3]] : water ? [[0, 0]] : place ? [[0, -15], [0, 15], [0, 0]] :
          [[0, 0], [0, -h-6], [0, h+6]];
        if (compact && country && !us) shifts.push([-10, 0], [9, 0], [-10, -5], [8, -6], [-12, 6]);
        for (const [offsetX, offsetY] of shifts) {
          const x = anchor + offsetX, yy = y + offsetY;
          if (x < half || x + half > width || yy < h || yy + h > height) continue;
          if (occupied.some(([l,t,r,b]) => x + half > l && x - half < r && yy + h > t && yy - h < b)) continue;
          const margin = place ? 6 : 2;
          occupied.push([x - half - margin, yy - h - 1, x + half + margin, yy + h + 1]);
          placed.add(key);
          ctx.strokeStyle = water ? '#d0f4f890' : '#fffffff2';
          ctx.lineWidth = water ? 1.5 : 3;
          ctx.strokeText(name, x, yy);
          ctx.fillStyle = water ? '#276c89' : country ? '#233c42' : place ? '#3d5065' : '#405b53';
          ctx.fillText(name, x, yy);
          return true;
        }
      }
      const size = scale < .34 ? 9 : compact ? 10 : 12;
      for (let i = 0; i < base.countries.length; i++) {
        const [lon, lat, name, rank] = base.countries[i];
        if (i >= 7 && scale < rank * .85) continue;
        const font = size + (scale >= 2 ? 2 : 0);
        if (name === 'United States' && scale < 1.25) {
          // Keep the label between the coastal markers instead of displacing it south.
          if (scale >= .8 && label(lon, lat, name, 'country', Math.min(font, scale * 12.3))) continue;
          label(lon, lat, 'USA', 'country', Math.min(font, scale * 29));
        } else {
          label(lon, lat, name, 'country', font);
        }
      }
      if (scale >= .65) {
        for (const [lon, lat, name, rank] of oceanNames) {
          if (rank <= density) label(lon, lat, name, 'ocean',size);
        }
      }
      if (scale >= 4) {
        for (const [lon, lat, name, rank] of extra.labels) {
          if (rank > scale * 1.18) break;
          if (lon >= west && lon <= east && lat >= south && lat <= latTop)
            label(lon, lat, name, 'province',size + (scale > 9 ? 1 : 0));
        }
      }
      if (scale >= 7) {
        for (const [lon, lat, name, rank] of extra.places) {
          if (rank > scale) break;
          if (lon >= west && lon <= east && lat >= south && lat <= latTop)
            label(lon, lat, name, 'place',size - (compact ? 0 : 1));
        }
      }
    }

    return (left, north, zoom) => {
      scene = {left, north, zoom};
      clearTimeout(settleTimer);
      settleTimer = zoom > 1 ? setTimeout(() => {
        settleTimer = null;
        refresh();
      }, 90) : null;
      refresh();
    };
  }

  const surface = document.querySelector('#visitor-map .map-surface');
  if (!surface) return;
  const image = surface.querySelector('img');
  const viewport = surface.querySelector('.map-window');
  const geo = surface.querySelector('.map-geo');
  const controls = surface.querySelector('.map-controls');
  const hint = surface.querySelector('.map-hint');
  const [plus, minus, reset] = controls.querySelectorAll('button');

  const bar = surface.querySelector('.map-stats');
  let traffic = [], coverage = [];

  function renderStatistics() {
    const metrics = [...traffic, ...coverage];
    bar.replaceChildren(...metrics.map(([label, value]) => {
      const item = document.createElement('div');
      const number = document.createElement('strong');
      const caption = document.createElement('span');
      number.textContent = value.toLocaleString('en-US');
      caption.textContent = label;
      item.append(number, caption);
      return item;
    }));
    bar.hidden = !metrics.length;
  }

  // The published snapshot already combines all generations of the counter.
  // Load it independently so an unavailable report never delays the map.
  async function loadTraffic() {
    for (const url of [bar.dataset.totals, bar.dataset.cdn]) {
      if (!url) continue;
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 4000);
      try {
        const response = await fetch(url, {signal: controller.signal, referrerPolicy: 'no-referrer'});
        if (!response.ok) continue;
        const {visitors, pageviews, countries} = await response.json();
        if (!Number.isSafeInteger(visitors) || visitors < 1 ||
            !Number.isSafeInteger(pageviews) || pageviews < visitors) continue;
        const counts = Object.entries(countries || {});
        if (!counts.every(([code, n]) => /^[A-Z]{2}$/.test(code) && Number.isSafeInteger(n) && n > 0) ||
            counts.reduce((sum, [, n]) => sum + n, 0) !== visitors) continue;
        traffic = [['Visitors', visitors], ['Pageviews', pageviews]];
        renderStatistics();
        return;
      } catch {
        // Keep the coverage figures if neither snapshot is available.
      } finally {
        clearTimeout(timer);
      }
    }
  }

  loadTraffic();

  // Save only public markers and coverage for the bundled map, never the terrain.
  function recoverMarkers(markers, regions, world, top) {
    const current = {markers, regions, world, top};
    try {
      const key = 'visitor-map:v1:' + image.dataset.archive;
      if (!image.onerror) {
        const raw = localStorage.getItem(key);
        if (!raw || raw.length > 65536) return current;
        const saved = JSON.parse(raw);
        if (saved.world === world && saved.top === top && Number.isInteger(saved.regions) &&
            saved.regions >= regions && Array.isArray(saved.markers) &&
            saved.markers.length >= markers.length && saved.markers.every(validMarker)) return saved;
      } else {
        const data = JSON.stringify(current);
        if (data.length <= 65536) localStorage.setItem(key, data);
      }
    } catch {
      // Private browsing and storage limits must not prevent the map from loading.
    }
    return current;

    function validMarker(m) {
      return m && typeof m.name === 'string' && m.name.length > 0 &&
        Number.isFinite(m.x) && m.x >= 0 && m.x <= world &&
        Number.isFinite(m.y) && m.y >= top && m.y <= top + world / 2 &&
        Number.isFinite(m.r) && m.r > 0 && m.r < 20;
    }
  }

  async function enhance() {
    const response = await fetch(image.currentSrc || image.src, {referrerPolicy: 'no-referrer'});
    if (!response.ok) return;
    const doc = new DOMParser().parseFromString(await response.text(), 'image/svg+xml');
    const box = doc.documentElement.viewBox?.baseVal;
    if (!box?.width || !box.height) return;

    // The generated background uses hundredths of a map unit. Copy geometry only.
    const paths = ['land', 'borders'].map(id => doc.getElementById(id)?.getAttribute('d'));
    if (paths.some(d => !d || !/^[Mlz0-9 .-]+$/.test(d))) return;

    const world = box.width;
    const top = Number(doc.getElementById('geography')?.getAttribute('data-top'));
    if (!(top > box.y && top + world / 2 <= box.y + box.height)) return;
    const units = world / 360;
    const projectY = y => top + (overviewNorth - miller(90 - (y - top) / units)) * units;
    const minNorth = projectY(top), maxSouth = projectY(top + world / 2);
    const points = [];
    for (const dot of doc.querySelectorAll('circle')) {
      const name = dot.querySelector('title')?.textContent.trim();
      const x = Number(dot.getAttribute('cx'));
      const y = Number(dot.getAttribute('cy'));
      const r = Number(dot.getAttribute('r'));
      if (!name || !(x >= 0 && x <= world && y >= top && y <= top + world / 2 && r > 0 && r < 20)) continue;
      points.push({name, x, y, r});
    }
    if (!points.length) return;

    // During deployment the previous export can still contain a third metric.
    const stats = doc.getElementById('statistics');
    if (!stats) return;
    const labels = stats.querySelectorAll('.caption');
    const values = stats.querySelectorAll('.value');
    if (labels.length < 2 || values.length !== labels.length) return;
    const count = i => Number(values[i].textContent.replace(/,/g, ''));
    if (count(0) !== points.length || !Number.isInteger(count(1))) return;
    const {markers, regions} = recoverMarkers(points, count(1), world, top);
    const cities = [];
    for (const {name, x, y, r} of markers) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'map-city';
      button.setAttribute('aria-label', name);
      const city = {name, x, y: projectY(y), r, button};
      cities.push(city);
      button.addEventListener('focus', () => show(city));
      button.addEventListener('blur', hide);
      viewport.appendChild(button);
    }
    const paint = visitorAtlas(geo, paths, world, top, cities, geo.dataset.root, projectY);
    coverage = [['Countries / regions', regions], ['Mapped cities', cities.length]];
    renderStatistics();
    surface.querySelector('.map-static').hidden = true;
    viewport.hidden = controls.hidden = false;
    surface.closest('#visitor-map').hidden = false;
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
      north = zoom === 1 ? top : clamp(north, minNorth, maxSouth - w / 2);
      paint(left, north, zoom);
      const size = clamp(viewport.clientWidth / 580, .95, 1.32) * (zoom === 1 ? 1.18 : 1.6);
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
      let level = Math.max(5, 4700 / viewport.clientWidth);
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

    let pickedCity = false;
    viewport.addEventListener('dblclick', event => {
      // A tap on a marker already zooms. Do not zoom a second time when
      // the browser recognizes that tap as part of a double click.
      if (pickedCity || nearest(event)) return;
      const rect = viewport.getBoundingClientRect();
      zoomAt(zoom * 2, (event.clientX - rect.left) / rect.width,
             (event.clientY - rect.top) / rect.height);
    });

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
      pickedCity = Boolean(city);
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
    coverage = [];
    renderStatistics();
    viewport.hidden = controls.hidden = true;
  }).finally(() => {
    if (!image.onerror) document.getElementById('map-saved').hidden = false;
    surface.closest('#visitor-map').hidden = false;
  });
  if (image.complete && image.naturalWidth) start();
  else {
    image.addEventListener('load', start, {once: true});
    // A blocked image request can hang indefinitely without firing an error.
    setTimeout(function retry() {
      if (image.complete || !image.onerror) return;
      image.onerror();
      if (image.onerror) setTimeout(retry, 4000);
    }, 4000);
  }
})();
