import { useEffect, useRef } from 'react';

interface WingLoop {
  side: -1 | 1;
  /** Upper/lower wing reach in normalized screen fraction. */
  rx: number;
  ry: number;
  /** Vertical displacement of the loop center relative to screen center. */
  cyOffset: number;
  /** Bezier swirl parameters creating silky reference-style butterfly loops. */
  ctrl1x: number;
  ctrl1y: number;
  ctrl2x: number;
  ctrl2y: number;
  tipX: number;
  tipY: number;
  phase: number;
  speed: number;
  width: number;
  alpha: number;
  stroke: string;
  glow: string;
  blur: number;
}

interface FloatingMote {
  x: number;
  y: number;
  r: number;
  vx: number;
  vy: number;
  phase: number;
  color: string;
  baseAlpha: number;
}

function buildWingLoops(): WingLoop[] {
  const loops: WingLoop[] = [];

  // Inspired directly by symmetric fractal energy-wing artwork:
  // sweeping arched upper & lower loops anchored horizontally along the card centerline.
  const templates: ReadonlyArray<{
    rx: number;
    ry: number;
    cyOffset: number;
    ctrl1x: number;
    ctrl1y: number;
    ctrl2x: number;
    ctrl2y: number;
    tipX: number;
    tipY: number;
    phase: number;
    speed: number;
    width: number;
    alpha: number;
    blur: number;
    tone: number; // 0 = bright primary (lime/pink), 1 = mid (teal/rose), 2 = deep (dark teal/magenta)
  }> = [
    // Sweeping outer upper wing arches
    { rx: 0.44, ry: 0.36, cyOffset: -0.02, ctrl1x: 0.08, ctrl1y: -0.34, ctrl2x: 0.42, ctrl2y: -0.44, tipX: 0.47, tipY: -0.08, phase: 0.0, speed: 0.24, width: 2.0, alpha: 0.78, blur: 20, tone: 0 },
    { rx: 0.39, ry: 0.31, cyOffset: -0.01, ctrl1x: 0.14, ctrl1y: -0.42, ctrl2x: 0.34, ctrl2y: -0.3, tipX: 0.42, tipY: -0.02, phase: 0.8, speed: 0.22, width: 1.35, alpha: 0.62, blur: 14, tone: 1 },
    { rx: 0.49, ry: 0.27, cyOffset: -0.04, ctrl1x: 0.11, ctrl1y: -0.22, ctrl2x: 0.46, ctrl2y: -0.36, tipX: 0.51, tipY: -0.01, phase: 1.7, speed: 0.2, width: 1.1, alpha: 0.56, blur: 14, tone: 1 },
    { rx: 0.33, ry: 0.26, cyOffset: -0.03, ctrl1x: 0.19, ctrl1y: -0.38, ctrl2x: 0.28, ctrl2y: -0.18, tipX: 0.35, tipY: -0.05, phase: 2.4, speed: 0.28, width: 1.6, alpha: 0.66, blur: 16, tone: 2 },
    // Sweeping inner curling filaments
    { rx: 0.28, ry: 0.22, cyOffset: -0.01, ctrl1x: 0.04, ctrl1y: -0.25, ctrl2x: 0.32, ctrl2y: -0.24, tipX: 0.29, tipY: 0.02, phase: 3.1, speed: 0.26, width: 1.25, alpha: 0.72, blur: 16, tone: 0 },
    { rx: 0.37, ry: 0.18, cyOffset: 0.0, ctrl1x: 0.12, ctrl1y: -0.15, ctrl2x: 0.36, ctrl2y: -0.2, tipX: 0.45, tipY: 0.0, phase: 3.9, speed: 0.21, width: 0.9, alpha: 0.5, blur: 10, tone: 0 },
    // Lower mirrored swooping petals
    { rx: 0.41, ry: 0.3, cyOffset: 0.02, ctrl1x: 0.11, ctrl1y: 0.32, ctrl2x: 0.39, ctrl2y: 0.36, tipX: 0.44, tipY: 0.06, phase: 0.5, speed: 0.23, width: 1.75, alpha: 0.68, blur: 18, tone: 1 },
    { rx: 0.32, ry: 0.34, cyOffset: 0.03, ctrl1x: 0.09, ctrl1y: 0.42, ctrl2x: 0.28, ctrl2y: 0.26, tipX: 0.36, tipY: 0.03, phase: 1.4, speed: 0.25, width: 1.3, alpha: 0.58, blur: 14, tone: 0 },
    { rx: 0.24, ry: 0.27, cyOffset: 0.04, ctrl1x: 0.16, ctrl1y: 0.29, ctrl2x: 0.23, ctrl2y: 0.14, tipX: 0.27, tipY: -0.02, phase: 2.8, speed: 0.27, width: 1.5, alpha: 0.52, blur: 15, tone: 2 },
    // Descending wing stem tendrils anchoring the lower half of the canvas
    { rx: 0.22, ry: 0.44, cyOffset: 0.04, ctrl1x: 0.26, ctrl1y: 0.18, ctrl2x: 0.21, ctrl2y: 0.36, tipX: 0.18, tipY: 0.5, phase: 4.2, speed: 0.18, width: 1.85, alpha: 0.58, blur: 18, tone: 1 },
    { rx: 0.29, ry: 0.42, cyOffset: 0.03, ctrl1x: 0.31, ctrl1y: 0.12, ctrl2x: 0.27, ctrl2y: 0.28, tipX: 0.21, tipY: 0.5, phase: 5.0, speed: 0.19, width: 0.95, alpha: 0.44, blur: 12, tone: 0 },
  ];

  const leftTones = [
    { stroke: 'rgba(182, 255, 0, 0.86)', glow: '#B6FF00' },
    { stroke: 'rgba(20, 184, 166, 0.78)', glow: '#0d9488' },
    { stroke: 'rgba(6, 128, 120, 0.74)', glow: '#063D3B' },
  ];
  const rightTones = [
    { stroke: 'rgba(255, 22, 138, 0.88)', glow: '#FF168A' },
    { stroke: 'rgba(244, 63, 152, 0.74)', glow: '#FF168A' },
    { stroke: 'rgba(190, 24, 93, 0.72)', glow: '#be185d' },
  ];

  for (let i = 0; i < templates.length; i += 1) {
    const t = templates[i];
    const lt = leftTones[t.tone];
    const rt = rightTones[t.tone];
    loops.push({ side: -1, ...t, stroke: lt.stroke, glow: lt.glow });
    loops.push({ side: 1, ...t, phase: t.phase + 0.4, stroke: rt.stroke, glow: rt.glow });
  }

  return loops;
}

function buildMotes(): FloatingMote[] {
  const colors = ['#B6FF00', '#14b8a6', '#2dd4bf', '#FF168A', '#ff6eb4'];
  const motes: FloatingMote[] = [];
  for (let i = 0; i < 26; i += 1) {
    const seed = (i + 1) * 9301 + 49297;
    const rx = ((seed * 17) % 1000) / 1000;
    const ry = ((seed * 31) % 1000) / 1000;
    const isLeft = rx < 0.5;
    motes.push({
      x: rx,
      y: ry,
      r: 1.0 + ((i * 7) % 10) * 0.16,
      vx: (i % 2 === 0 ? 1 : -1) * (0.003 + (i % 5) * 0.0012),
      vy: -(0.005 + (i % 6) * 0.0015),
      phase: i * 0.7,
      color: isLeft ? colors[i % 3] : colors[3 + (i % 2)],
      baseAlpha: 0.24 + (i % 4) * 0.11,
    });
  }
  return motes;
}

const LOOPS = buildWingLoops();
const MOTES = buildMotes();

/**
 * Lightweight, DPR-capped HTML5 Canvas rendering symmetric deep-teal (#063D3B),
 * neon-lime (#B6FF00), and electric-pink (#FF168A) sweeping fractal butterfly
 * wing loops and tapered optical flares. Draws a single static frame when
 * `prefers-reduced-motion: reduce` is active and pauses when hidden.
 */
export function HolographicBackdrop() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || typeof window === 'undefined') return;
    if (typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent)) return;

    const ctx = canvas.getContext('2d', { alpha: true });
    if (!ctx) return;

    const reducedMotionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    let prefersReduced = Boolean(reducedMotionQuery?.matches);

    let width = 0;
    let height = 0;
    let dpr = 1;
    let rafId = 0;
    let lastTime = performance.now();
    let elapsed = 0;
    let targetPx = 0;
    let targetPy = 0;
    let smoothPx = 0;
    let smoothPy = 0;

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const drawTaperedBeam = (
      cx: number,
      cy: number,
      side: -1 | 1,
      reach: number,
      halfHeight: number,
      innerColor: string,
      midColor: string,
    ) => {
      const tipX = cx + side * reach;
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      ctx.beginPath();
      ctx.moveTo(cx + side * 60, cy - halfHeight);
      ctx.quadraticCurveTo(cx + side * reach * 0.45, cy - halfHeight * 0.25, tipX, cy);
      ctx.quadraticCurveTo(cx + side * reach * 0.45, cy + halfHeight * 0.25, cx + side * 60, cy + halfHeight);
      ctx.closePath();

      const grad = ctx.createLinearGradient(cx + side * 60, cy, tipX, cy);
      grad.addColorStop(0, innerColor);
      grad.addColorStop(0.35, midColor);
      grad.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = grad;
      ctx.filter = 'blur(8px)';
      ctx.fill();
      ctx.restore();
    };

    const drawFrame = (t: number) => {
      ctx.clearRect(0, 0, width, height);
      const cx = width * 0.5;
      const cy = height * 0.5;
      const isNarrow = width < 640;
      const xScale = isNarrow ? 1.3 : 1.0;

      // Soft luminous wing core halos behind left & right glass edges
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';

      const leftCore = ctx.createRadialGradient(
        cx - width * (isNarrow ? 0.34 : 0.23) + smoothPx * 14,
        cy + smoothPy * 10,
        0,
        cx - width * (isNarrow ? 0.3 : 0.22),
        cy,
        Math.max(width, height) * 0.32,
      );
      leftCore.addColorStop(0, 'rgba(182, 255, 0, 0.28)');
      leftCore.addColorStop(0.28, 'rgba(13, 148, 136, 0.24)');
      leftCore.addColorStop(0.62, 'rgba(6, 61, 59, 0.2)');
      leftCore.addColorStop(1, 'rgba(6, 61, 59, 0)');
      ctx.fillStyle = leftCore;
      ctx.fillRect(0, 0, width, height);

      const rightCore = ctx.createRadialGradient(
        cx + width * (isNarrow ? 0.34 : 0.23) + smoothPx * 14,
        cy - smoothPy * 10,
        0,
        cx + width * (isNarrow ? 0.3 : 0.22),
        cy,
        Math.max(width, height) * 0.32,
      );
      rightCore.addColorStop(0, 'rgba(255, 22, 138, 0.3)');
      rightCore.addColorStop(0.32, 'rgba(190, 24, 93, 0.18)');
      rightCore.addColorStop(0.65, 'rgba(92, 12, 56, 0.08)');
      rightCore.addColorStop(1, 'rgba(255, 22, 138, 0)');
      ctx.fillStyle = rightCore;
      ctx.fillRect(0, 0, width, height);
      ctx.restore();

      // Tapered optical diamond flares radiating left & right (no flat rectangular edges)
      drawTaperedBeam(
        cx + smoothPx * 6,
        cy + smoothPy * 5,
        -1,
        width * 0.56,
        isNarrow ? 18 : 26,
        'rgba(182, 255, 0, 0.4)',
        'rgba(13, 148, 136, 0.28)',
      );
      drawTaperedBeam(
        cx + smoothPx * 6,
        cy + smoothPy * 5,
        1,
        width * 0.56,
        isNarrow ? 18 : 26,
        'rgba(255, 22, 138, 0.42)',
        'rgba(190, 24, 93, 0.26)',
      );

      // Sweeping silky Bezier butterfly-wing energy loops
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < LOOPS.length; i += 1) {
        const l = LOOPS[i];
        const s = l.side;
        const drift = Math.sin(t * l.speed + l.phase);
        const drift2 = Math.cos(t * (l.speed * 0.82) + l.phase * 1.15);
        const pxShift = smoothPx * s * 14;
        const pyShift = smoothPy * 14;

        const startX = cx + s * (width * 0.06 * xScale) + pxShift * 0.35;
        const startY = cy + height * (l.cyOffset + drift * 0.012);
        const c1x = cx + s * (width * (l.ctrl1x + drift * 0.025) * xScale) + pxShift * 0.7;
        const c1y = cy + height * (l.ctrl1y + drift2 * 0.032) + pyShift * 0.7;
        const c2x = cx + s * (width * (l.ctrl2x + drift2 * 0.028) * xScale) + pxShift;
        const c2y = cy + height * (l.ctrl2y + drift * 0.028) + pyShift;
        const tipX = cx + s * (width * l.tipX * xScale) + pxShift * 1.1;
        const tipY = cy + height * (l.tipY + drift2 * 0.018) + pyShift * 0.8;

        ctx.strokeStyle = l.stroke;
        ctx.shadowColor = l.glow;
        ctx.shadowBlur = l.blur;
        ctx.lineWidth = l.width;
        ctx.globalAlpha = l.alpha;

        // Primary sweeping wing ribbon
        ctx.beginPath();
        ctx.moveTo(startX, startY);
        ctx.bezierCurveTo(c1x, c1y, c2x, c2y, tipX, tipY);
        ctx.stroke();

        // Fine offset echo filament to create authentic multi-strand silkiness
        ctx.lineWidth = Math.max(0.65, l.width * 0.48);
        ctx.globalAlpha = l.alpha * 0.56;
        ctx.shadowBlur = l.blur * 0.55;
        ctx.beginPath();
        ctx.moveTo(startX + s * 10, startY + 6);
        ctx.bezierCurveTo(
          c1x + s * 18,
          c1y * 0.96 + cy * 0.04,
          c2x - s * 14,
          c2y + drift * 12,
          tipX + s * 12,
          tipY - 10,
        );
        ctx.stroke();
      }
      ctx.restore();

      // Subtle floating holographic particles
      ctx.save();
      ctx.globalCompositeOperation = 'lighter';
      for (let i = 0; i < MOTES.length; i += 1) {
        const m = MOTES[i];
        const px = (((m.x + t * m.vx) % 1) + 1) % 1;
        const py = (((m.y + t * m.vy) % 1) + 1) % 1;
        const pulse = 0.6 + 0.4 * Math.sin(t * 1.5 + m.phase);
        const mx = px * width + smoothPx * (i % 2 === 0 ? 12 : -12);
        const my = py * height + smoothPy * 10;
        ctx.fillStyle = m.color;
        ctx.globalAlpha = m.baseAlpha * pulse;
        ctx.shadowColor = m.color;
        ctx.shadowBlur = 10;
        ctx.beginPath();
        ctx.arc(mx, my, m.r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    };

    const tick = (now: number) => {
      const dt = Math.min((now - lastTime) / 1000, 0.05);
      lastTime = now;
      if (!document.hidden) {
        elapsed += dt;
        smoothPx += (targetPx - smoothPx) * Math.min(1, dt * 4.5);
        smoothPy += (targetPy - smoothPy) * Math.min(1, dt * 4.5);
        drawFrame(elapsed);
      }
      if (!prefersReduced) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    const handlePointerMove = (e: PointerEvent) => {
      if (e.pointerType === 'touch' || prefersReduced) return;
      targetPx = (e.clientX / Math.max(1, width) - 0.5) * 2;
      targetPy = (e.clientY / Math.max(1, height) - 0.5) * 2;
    };

    const handlePointerLeave = () => {
      targetPx = 0;
      targetPy = 0;
    };

    const handleMotionChange = (e: MediaQueryListEvent) => {
      prefersReduced = e.matches;
      window.cancelAnimationFrame(rafId);
      if (prefersReduced) {
        smoothPx = 0;
        smoothPy = 0;
        drawFrame(elapsed);
      } else {
        lastTime = performance.now();
        rafId = window.requestAnimationFrame(tick);
      }
    };

    resize();
    drawFrame(0);
    if (!prefersReduced) {
      rafId = window.requestAnimationFrame(tick);
    }

    window.addEventListener('resize', resize, { passive: true });
    window.addEventListener('pointermove', handlePointerMove, { passive: true });
    window.addEventListener('pointerleave', handlePointerLeave, { passive: true });
    reducedMotionQuery?.addEventListener?.('change', handleMotionChange);

    return () => {
      window.cancelAnimationFrame(rafId);
      window.removeEventListener('resize', resize);
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerleave', handlePointerLeave);
      reducedMotionQuery?.removeEventListener?.('change', handleMotionChange);
    };
  }, []);

  return <canvas ref={canvasRef} className="tf-auth-canvas" aria-hidden="true" />;
}
