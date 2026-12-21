(() => {
  const surface = document.querySelector('#visitor-map .map-surface');
  if (!surface) return;
  const image = surface.querySelector('img');
  const hint = surface.querySelector('.map-hint');

  async function addCities() {
    // Read labels and positions from the displayed map. Never insert remote markup.
    const response = await fetch(image.currentSrc || image.src, {referrerPolicy: 'no-referrer'});
    if (!response.ok) return;
    const svg = new DOMParser().parseFromString(await response.text(), 'image/svg+xml');
    const box = svg.documentElement.viewBox?.baseVal;
    if (!box || !box.width || !box.height) return;

    const cities = [];
    for (const dot of svg.querySelectorAll('circle')) {
      const name = dot.querySelector('title')?.textContent.trim();
      if (!name) continue;
      const x = (Number(dot.getAttribute('cx')) - box.x) / box.width;
      const y = (Number(dot.getAttribute('cy')) - box.y) / box.height;
      if (!(x >= 0 && x <= 1 && y >= 0 && y <= 1)) continue;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'map-city';
      button.setAttribute('aria-label', name);
      button.style.left = x * 100 + '%';
      button.style.top = y * 100 + '%';
      button.style.width = (2 * Number(dot.getAttribute('r')) + 10) / box.width * 100 + '%';
      const city = {x, y, name, button};
      cities.push(city);
      button.addEventListener('focus', () => show(city));
      button.addEventListener('blur', hide);
      surface.appendChild(button);
    }
    if (!cities.length) return;

    let active;
    function hide() {
      active?.button.classList.remove('is-active');
      active = null;
      hint.hidden = true;
    }

    function show(city) {
      if (active === city) return;
      hide();
      if (!city) return;
      active = city;
      city.button.classList.add('is-active');
      hint.textContent = city.name;
      hint.hidden = false;
      const half = hint.offsetWidth / 2;
      const width = surface.clientWidth;
      hint.style.left = Math.max(half, Math.min(width - half, city.x * width)) + 'px';
      hint.style.top = city.button.style.top;
    }

    // Choose the closest dot when several touch targets overlap on a small screen.
    function nearest(event) {
      const rect = surface.getBoundingClientRect();
      let distance = event.pointerType === 'touch' ? 22 : 10;
      let result;
      for (const city of cities) {
        const d = Math.hypot(event.clientX - rect.left - city.x * rect.width,
                             event.clientY - rect.top - city.y * rect.height);
        if (d < distance) {
          result = city;
          distance = d;
        }
      }
      return result;
    }

    surface.addEventListener('pointermove', event => {
      if (event.pointerType !== 'touch') show(nearest(event));
    });
    surface.addEventListener('pointerleave', event => {
      if (event.pointerType !== 'touch') hide();
    });
    surface.addEventListener('click', event => {
      const city = (event.detail && nearest(event)) || cities.find(c => c.button === event.target);
      if (city) {
        event.preventDefault();
        show(city);
      }
    });
    document.addEventListener('pointerdown', event => {
      if (!surface.contains(event.target)) hide();
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape') hide();
    });
    window.addEventListener('resize', hide);
  }

  // The static map and enlargement link also work with older, unlabelled SVGs.
  const enhance = () => addCities().catch(() => {
    // If cross-origin requests are blocked, keep the original image and link.
  });
  if (image.complete && image.naturalWidth) enhance();
  else image.addEventListener('load', enhance, {once: true});
})();
