'use strict';

(() => {
  const canvas = document.getElementById('ascii-meadow');
  const toggle = document.getElementById('meadow-toggle');
  const announcement = document.getElementById('meadow-announcement');
  if (!canvas || !toggle) return;

  const context = canvas.getContext('2d');
  if (!context) {
    toggle.hidden = true;
    return;
  }

  const scenery = document.createElement('canvas');
  const sceneryContext = scenery.getContext('2d');
  const motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)');
  const monoFont = 'ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace';

  let enabled = false;
  let agentsExecuting = false;
  let width = 0;
  let height = 0;
  let ratio = 1;
  let blades = [];
  let windTraces = [];
  let animationFrame = 0;
  let previousFrame = 0;
  let sceneTime = 0;
  let windForce = 0;
  let randomSeed = 0x4f1bbcdc;

  function random() {
    randomSeed = (Math.imul(randomSeed, 1664525) + 1013904223) >>> 0;
    return randomSeed / 4294967296;
  }

  function noise(x, y) {
    let value = Math.imul(x + 17, 374761393) + Math.imul(y + 31, 668265263);
    value = Math.imul(value ^ (value >>> 13), 1274126177);
    return ((value ^ (value >>> 16)) >>> 0) / 4294967295;
  }

  function ridge(x, layer) {
    const centerDistance = Math.abs((x - width / 2) / Math.max(width / 2, 1));
    const valley = 1 - Math.min(centerDistance, 1);
    if (layer === 0) {
      return height * (0.27 + valley * 0.16)
        + Math.sin(x * 0.006 + 0.8) * 25
        + Math.sin(x * 0.015 + 2.1) * 9;
    }
    return height * (0.40 + valley * 0.13)
      + Math.sin(x * 0.008 + 3.4) * 30
      + Math.sin(x * 0.019 + 0.2) * 11;
  }

  function drawRidge(layer, color, textureColor) {
    const cellWidth = layer === 0 ? 11 : 9;
    const cellHeight = layer === 0 ? 15 : 13;
    const ridgePoints = [];

    sceneryContext.fillStyle = color;
    for (let x = -cellWidth; x <= width + cellWidth; x += cellWidth) {
      const y = ridge(x, layer);
      const slope = ridge(x + 3, layer) - ridge(x - 3, layer);
      const character = slope > 1.1 ? '\\' : slope < -1.1 ? '/' : '_';
      sceneryContext.fillText(character, x, y);
      ridgePoints.push({ x, y });
    }

    sceneryContext.fillStyle = textureColor;
    for (const point of ridgePoints) {
      const column = Math.round(point.x / cellWidth);
      const end = Math.min(height * 0.79, point.y + height * 0.25);
      for (let y = point.y + cellHeight; y < end; y += cellHeight) {
        const row = Math.round(y / cellHeight);
        const chance = noise(column + layer * 97, row + layer * 41);
        if (chance > 0.78) {
          const character = chance > 0.95 ? ':' : chance > 0.88 ? "'" : '.';
          sceneryContext.fillText(character, point.x, y);
        }
      }
    }
  }

  function buildScenery() {
    sceneryContext.setTransform(ratio, 0, 0, ratio, 0, 0);
    sceneryContext.clearRect(0, 0, width, height);

    const sky = sceneryContext.createLinearGradient(0, 0, 0, height);
    sky.addColorStop(0, '#07100d');
    sky.addColorStop(0.52, '#0b1511');
    sky.addColorStop(1, '#101a13');
    sceneryContext.fillStyle = sky;
    sceneryContext.fillRect(0, 0, width, height);

    sceneryContext.font = `11px ${monoFont}`;
    sceneryContext.textBaseline = 'top';
    sceneryContext.fillStyle = 'rgba(119, 153, 119, 0.17)';
    const moteCount = Math.floor(width / 30);
    for (let index = 0; index < moteCount; index += 1) {
      const x = random() * width;
      const y = 35 + random() * height * 0.34;
      sceneryContext.fillText(random() > 0.8 ? '+' : '.', x, y);
    }

    drawRidge(0, 'rgba(88, 126, 91, 0.34)', 'rgba(68, 105, 75, 0.18)');
    drawRidge(1, 'rgba(105, 151, 103, 0.46)', 'rgba(79, 124, 80, 0.28)');

    sceneryContext.fillStyle = 'rgba(91, 130, 83, 0.22)';
    for (let y = height * 0.69; y < height; y += 14) {
      for (let x = 0; x < width; x += 12) {
        const value = noise(Math.round(x / 12), Math.round(y / 14));
        if (value > 0.8) sceneryContext.fillText(value > 0.94 ? '_,_' : '.', x, y);
      }
    }
  }

  function buildGrass() {
    randomSeed = 0x4f1bbcdc;
    blades = [];
    windTraces = [];

    const count = Math.min(560, Math.max(150, Math.floor((width * height) / 3900)));
    for (let index = 0; index < count; index += 1) {
      const depth = random();
      blades.push({
        x: random() * (width + 100) - 50,
        baseY: height * (0.53 + depth * 0.51) + random() * 24,
        length: 28 + depth * Math.min(210, height * 0.24) + random() * 38,
        depth,
        phase: random() * Math.PI * 2,
        pace: 0.65 + random() * 0.75,
        lean: (random() - 0.5) * 12,
        segments: 3 + Math.floor(depth * 4),
        seedHead: random() > 0.91,
      });
    }
    blades.sort((a, b) => a.baseY - b.baseY);

    for (let index = 0; index < 18; index += 1) {
      windTraces.push({
        x: random() * (width + 300),
        y: height * (0.30 + random() * 0.56),
        speed: 100 + random() * 150,
        phase: random() * Math.PI * 2,
        length: 7 + Math.floor(random() * 10),
      });
    }
  }

  function resize() {
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    ratio = Math.min(window.devicePixelRatio || 1, 2);

    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    scenery.width = canvas.width;
    scenery.height = canvas.height;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.textBaseline = 'top';

    buildScenery();
    buildGrass();
    if (enabled) drawFrame(performance.now(), true);
  }

  function bladeCharacter(deltaX, fraction) {
    if (fraction > 0.87 && Math.abs(deltaX) < 0.7) return "'";
    if (deltaX > 1.15) return '/';
    if (deltaX < -1.15) return '\\';
    if (Math.abs(deltaX) > 0.45) return deltaX > 0 ? '/' : '\\';
    return fraction < 0.25 ? '!' : '|';
  }

  function drawGrass() {
    context.font = `12px ${monoFont}`;
    for (const blade of blades) {
      const travelingGust = 0.5 + 0.5 * Math.sin(sceneTime * 2.3 - blade.x * 0.012 + blade.phase * 0.15);
      const calmSway = Math.sin(sceneTime * blade.pace + blade.phase) * (1.4 + blade.depth * 3.7);
      const windBend = windForce * (12 + blade.depth * 48) * (0.30 + travelingGust * 0.88);
      const flutter = Math.sin(sceneTime * 5.2 + blade.phase) * windForce * (1 + blade.depth * 3);
      const bend = calmSway + windBend + flutter;
      const green = Math.round(103 + blade.depth * 61);
      const red = Math.round(48 + blade.depth * 40);
      const blue = Math.round(65 + blade.depth * 33);
      const alpha = 0.28 + blade.depth * 0.57;
      context.fillStyle = `rgba(${red}, ${green}, ${blue}, ${alpha})`;

      let previousX = blade.x;
      let previousY = blade.baseY;
      for (let segment = 1; segment <= blade.segments; segment += 1) {
        const fraction = segment / blade.segments;
        const curvedFraction = Math.pow(fraction, 1.65);
        const x = blade.x + bend * curvedFraction + blade.lean * fraction;
        const y = blade.baseY - blade.length * fraction + Math.abs(bend) * fraction * 0.10;
        const deltaX = x - previousX;
        const character = bladeCharacter(deltaX, fraction);
        context.fillText(character, x, y);
        previousX = x;
        previousY = y;
      }
      if (blade.seedHead && blade.depth > 0.4) {
        context.fillStyle = `rgba(137, 174, 105, ${alpha * 0.75})`;
        context.fillText(':', previousX - 1, previousY - 8);
      }
    }
  }

  function drawWind() {
    if (windForce < 0.08) return;
    context.font = `11px ${monoFont}`;
    for (const trace of windTraces) {
      const travel = trace.x + sceneTime * trace.speed * (0.35 + windForce);
      const x = ((travel % (width + 300)) + width + 300) % (width + 300) - 150;
      const y = trace.y + Math.sin(sceneTime * 1.8 + trace.phase) * 12;
      const alpha = Math.max(0, windForce - 0.08) * (0.11 + 0.08 * Math.sin(sceneTime + trace.phase));
      context.fillStyle = `rgba(151, 190, 146, ${alpha})`;
      context.fillText(`${'.'.repeat(2)}${'-'.repeat(trace.length)}`, x, y);
    }
  }

  function drawFrame(now, snap = false) {
    const elapsed = previousFrame ? Math.min((now - previousFrame) / 1000, 0.06) : 0;
    previousFrame = now;
    const targetForce = agentsExecuting ? 1 : 0;
    const response = agentsExecuting ? 1.9 : 1.25;
    windForce = snap || motionPreference.matches
      ? targetForce
      : windForce + (targetForce - windForce) * (1 - Math.exp(-elapsed * response));
    sceneTime += elapsed * (0.72 + windForce * 1.45);

    context.clearRect(0, 0, width, height);
    context.drawImage(scenery, 0, 0, width, height);
    drawWind();
    drawGrass();
  }

  function animate(now) {
    animationFrame = 0;
    if (!enabled || document.hidden || motionPreference.matches) return;
    drawFrame(now);
    animationFrame = window.requestAnimationFrame(animate);
  }

  function syncAnimation() {
    if (animationFrame) {
      window.cancelAnimationFrame(animationFrame);
      animationFrame = 0;
    }
    previousFrame = 0;
    if (!enabled) return;
    if (document.hidden || motionPreference.matches) {
      drawFrame(performance.now(), true);
      return;
    }
    animationFrame = window.requestAnimationFrame(animate);
  }

  function syncMode() {
    const windy = enabled && agentsExecuting;
    canvas.hidden = !enabled;
    document.body.classList.toggle('meadow-enabled', enabled);
    document.body.classList.toggle('meadow-wind', windy);
    toggle.setAttribute('aria-pressed', String(enabled));
    toggle.setAttribute('aria-label', enabled ? 'Desativar o vale de grama ASCII' : 'Ativar o vale de grama ASCII');
    toggle.title = enabled
      ? (windy ? 'Os agentes trouxeram o vento' : 'O vale respira devagar')
      : 'Uma portinha entre a grama';
    toggle.dataset.mode = !enabled ? 'off' : windy ? 'wind' : 'calm';
    if (announcement) {
      announcement.textContent = !enabled
        ? ''
        : windy
          ? 'Vale ativado. Os agentes estão executando e o vento aumentou.'
          : 'Vale ativado. A grama se move suavemente.';
    }
    syncAnimation();
  }

  toggle.addEventListener('click', () => {
    enabled = !enabled;
    if (enabled) resize();
    syncMode();
  });

  window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', syncAnimation);
  if (typeof motionPreference.addEventListener === 'function') {
    motionPreference.addEventListener('change', syncAnimation);
  }

  window.asciiMeadow = Object.freeze({
    setExecuting(value) {
      const next = Boolean(value);
      if (agentsExecuting === next) return;
      agentsExecuting = next;
      syncMode();
    },
    getState() {
      return {
        enabled,
        agentsExecuting,
        mode: toggle.dataset.mode || 'off',
        windForce,
      };
    },
  });

  syncMode();
})();
