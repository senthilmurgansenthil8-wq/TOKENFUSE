import { memo } from 'react';

interface NeuralNode {
  id: string;
  x: number;
  y: number;
  r: number;
  tone: 'primary' | 'secondary';
  pulseDelay: string;
}

interface NeuralEdge {
  from: string;
  to: string;
  tone: 'primary' | 'secondary';
  flowDelay: string;
  flowDuration: string;
}

const NEURAL_NODES: NeuralNode[] = [
  { id: 'n1', x: 95, y: 155, r: 3.5, tone: 'primary', pulseDelay: '0s' },
  { id: 'n2', x: 215, y: 110, r: 4.5, tone: 'secondary', pulseDelay: '0.8s' },
  { id: 'n3', x: 265, y: 235, r: 3.5, tone: 'primary', pulseDelay: '1.6s' },
  { id: 'n4', x: 145, y: 315, r: 4, tone: 'secondary', pulseDelay: '2.2s' },
  { id: 'n5', x: 380, y: 170, r: 3, tone: 'primary', pulseDelay: '1.1s' },
  { id: 'n6', x: 460, y: 95, r: 3.5, tone: 'primary', pulseDelay: '2.8s' },
  { id: 'n7', x: 390, y: 365, r: 3, tone: 'secondary', pulseDelay: '0.5s' },
  { id: 'n8', x: 760, y: 120, r: 3.5, tone: 'secondary', pulseDelay: '1.4s' },
  { id: 'n9', x: 890, y: 185, r: 4.5, tone: 'primary', pulseDelay: '0.3s' },
  { id: 'n10', x: 1030, y: 130, r: 3.5, tone: 'secondary', pulseDelay: '2.1s' },
  { id: 'n11', x: 1120, y: 255, r: 4, tone: 'primary', pulseDelay: '1.7s' },
  { id: 'n12', x: 965, y: 320, r: 3.5, tone: 'secondary', pulseDelay: '2.6s' },
  { id: 'n13', x: 820, y: 345, r: 3, tone: 'primary', pulseDelay: '0.9s' },
  { id: 'n14', x: 615, y: 225, r: 3, tone: 'primary', pulseDelay: '1.9s' },
];

const NODE_BY_ID = Object.fromEntries(NEURAL_NODES.map((n) => [n.id, n])) as Record<
  string,
  NeuralNode
>;

const NEURAL_EDGES: NeuralEdge[] = [
  { from: 'n1', to: 'n2', tone: 'primary', flowDelay: '0s', flowDuration: '7s' },
  { from: 'n2', to: 'n3', tone: 'secondary', flowDelay: '1.2s', flowDuration: '8s' },
  { from: 'n1', to: 'n4', tone: 'primary', flowDelay: '2.1s', flowDuration: '9s' },
  { from: 'n3', to: 'n4', tone: 'secondary', flowDelay: '0.6s', flowDuration: '7.5s' },
  { from: 'n2', to: 'n5', tone: 'primary', flowDelay: '1.8s', flowDuration: '8.5s' },
  { from: 'n5', to: 'n6', tone: 'primary', flowDelay: '0.4s', flowDuration: '6.8s' },
  { from: 'n3', to: 'n5', tone: 'secondary', flowDelay: '2.9s', flowDuration: '9.2s' },
  { from: 'n3', to: 'n7', tone: 'primary', flowDelay: '1.5s', flowDuration: '8.2s' },
  { from: 'n4', to: 'n7', tone: 'secondary', flowDelay: '3.1s', flowDuration: '10s' },
  { from: 'n6', to: 'n14', tone: 'primary', flowDelay: '1.0s', flowDuration: '9.5s' },
  { from: 'n5', to: 'n14', tone: 'secondary', flowDelay: '2.4s', flowDuration: '8.8s' },
  { from: 'n14', to: 'n8', tone: 'primary', flowDelay: '0.7s', flowDuration: '8.4s' },
  { from: 'n14', to: 'n9', tone: 'secondary', flowDelay: '2.0s', flowDuration: '9.6s' },
  { from: 'n8', to: 'n9', tone: 'secondary', flowDelay: '0.2s', flowDuration: '7.2s' },
  { from: 'n9', to: 'n10', tone: 'primary', flowDelay: '1.6s', flowDuration: '7.8s' },
  { from: 'n10', to: 'n11', tone: 'secondary', flowDelay: '2.7s', flowDuration: '8.6s' },
  { from: 'n9', to: 'n12', tone: 'primary', flowDelay: '1.1s', flowDuration: '7.4s' },
  { from: 'n11', to: 'n12', tone: 'secondary', flowDelay: '3.3s', flowDuration: '8.9s' },
  { from: 'n12', to: 'n13', tone: 'primary', flowDelay: '0.9s', flowDuration: '8.0s' },
  { from: 'n9', to: 'n13', tone: 'secondary', flowDelay: '2.2s', flowDuration: '9.4s' },
  { from: 'n8', to: 'n13', tone: 'primary', flowDelay: '1.9s', flowDuration: '10.2s' },
];

interface Particle {
  left: string;
  top: string;
  size: number;
  delay: string;
  duration: string;
  tone: 'primary' | 'secondary';
  depth: 'far' | 'mid' | 'near';
}

const PARTICLES: Particle[] = [
  { left: '6%', top: '16%', size: 2, delay: '0s', duration: '24s', tone: 'primary', depth: 'far' },
  { left: '14%', top: '68%', size: 3.5, delay: '2s', duration: '17s', tone: 'secondary', depth: 'near' },
  { left: '22%', top: '34%', size: 2.5, delay: '4s', duration: '20s', tone: 'primary', depth: 'mid' },
  { left: '31%', top: '82%', size: 2, delay: '1s', duration: '26s', tone: 'primary', depth: 'far' },
  { left: '42%', top: '12%', size: 3, delay: '5s', duration: '18s', tone: 'secondary', depth: 'mid' },
  { left: '51%', top: '54%', size: 2, delay: '3s', duration: '25s', tone: 'primary', depth: 'far' },
  { left: '59%', top: '26%', size: 3.5, delay: '6s', duration: '16s', tone: 'secondary', depth: 'near' },
  { left: '67%', top: '76%', size: 2.5, delay: '2.5s', duration: '21s', tone: 'primary', depth: 'mid' },
  { left: '75%', top: '40%', size: 3, delay: '0.8s', duration: '19s', tone: 'secondary', depth: 'mid' },
  { left: '84%', top: '18%', size: 2, delay: '4.5s', duration: '23s', tone: 'primary', depth: 'far' },
  { left: '91%', top: '62%', size: 3.5, delay: '3.2s', duration: '15s', tone: 'secondary', depth: 'near' },
  { left: '18%', top: '50%', size: 2, delay: '6.5s', duration: '27s', tone: 'primary', depth: 'far' },
  { left: '48%', top: '88%', size: 2.5, delay: '1.5s', duration: '22s', tone: 'secondary', depth: 'mid' },
  { left: '79%', top: '84%', size: 2, delay: '3.8s', duration: '24s', tone: 'primary', depth: 'far' },
  { left: '36%', top: '22%', size: 3, delay: '2.1s', duration: '19s', tone: 'primary', depth: 'mid' },
  { left: '88%', top: '32%', size: 2.5, delay: '5.3s', duration: '20s', tone: 'secondary', depth: 'mid' },
];

/**
 * 7-Layer 3D Virtual Holographic AI Universe Backdrop.
 * Pure CSS 3D transforms + lightweight SVG — zero heavy 3D libraries, zero JS animation loops.
 * Automatically reacts to the active theme palette (`neon-blue` | `dual` | `neon-rose`).
 */
export const HolographicBackground = memo(function HolographicBackground() {
  return (
    <div className="tf-holo-stage" aria-hidden="true">
      {/* Layer 1: Deep atmospheric virtual space */}
      <div className="tf-holo-base" />
      <div className="tf-uni-horizon" />

      {/* Layer 2: Large blurred ambient light fields & vertical volumetric beams */}
      <div className="tf-holo-orb tf-holo-orb-1" />
      <div className="tf-holo-orb tf-holo-orb-2" />
      <div className="tf-holo-orb tf-holo-orb-3" />
      <div className="tf-uni-beam tf-uni-beam-1" />
      <div className="tf-uni-beam tf-uni-beam-2" />

      {/* Layer 3: 3D Perspective scrolling cyber floor grid */}
      <div className="tf-uni-grid-stage">
        <div className="tf-uni-grid-plane" />
      </div>

      {/* Layer 4: Animated SVG Neural Network with pulsing nodes & travelling data signals */}
      <svg
        className="tf-uni-neural"
        viewBox="0 0 1200 680"
        preserveAspectRatio="xMidYMid slice"
        fill="none"
      >
        <defs>
          <filter id="tf-node-glow" x="-60%" y="-60%" width="220%" height="220%">
            <feGaussianBlur stdDeviation="3.2" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>

        {/* Base synaptic lines */}
        {NEURAL_EDGES.map((edge, idx) => {
          const a = NODE_BY_ID[edge.from];
          const b = NODE_BY_ID[edge.to];
          const stroke =
            edge.tone === 'primary'
              ? 'var(--tf-accent-primary)'
              : 'var(--tf-accent-secondary)';
          return (
            <g key={`e-${idx}`}>
              <line
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                stroke={stroke}
                strokeWidth="1"
                strokeOpacity="0.24"
              />
              <line
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                stroke={stroke}
                strokeWidth="1.6"
                strokeLinecap="round"
                className="tf-neural-pulse-line"
                style={{
                  animationDelay: edge.flowDelay,
                  animationDuration: edge.flowDuration,
                }}
              />
            </g>
          );
        })}

        {/* Glowing neural nodes */}
        {NEURAL_NODES.map((node) => {
          const color =
            node.tone === 'primary'
              ? 'var(--tf-accent-primary)'
              : 'var(--tf-accent-secondary)';
          return (
            <g key={node.id} filter="url(#tf-node-glow)">
              <circle
                cx={node.x}
                cy={node.y}
                r={node.r * 2.5}
                fill={color}
                fillOpacity="0.14"
                className="tf-neural-node-halo"
                style={{ animationDelay: node.pulseDelay }}
              />
              <circle cx={node.x} cy={node.y} r={node.r} fill={color} fillOpacity="0.85" />
              <circle cx={node.x} cy={node.y} r={node.r * 0.45} fill="#ffffff" fillOpacity="0.9" />
            </g>
          );
        })}
      </svg>

      {/* Layer 5A: 3D Concentric Rotating Holographic Rings */}
      <div className="tf-uni-rings-anchor">
        <div className="tf-uni-rings-3d">
          <div className="tf-holo-ring tf-holo-ring-outer" />
          <div className="tf-holo-ring tf-holo-ring-mid" />
          <div className="tf-holo-ring tf-holo-ring-inner" />
          <div className="tf-holo-ring tf-holo-ring-core" />
        </div>
      </div>

      {/* Layer 5B: Floating 3D-inspired holographic geometric wireframe structures */}
      <svg
        className="tf-geo-float tf-geo-hex hidden sm:block"
        viewBox="0 0 120 120"
        fill="none"
      >
        <polygon
          points="60,8 106,34 106,86 60,112 14,86 14,34"
          stroke="var(--tf-accent-primary)"
          strokeWidth="1.1"
          strokeOpacity="0.48"
        />
        <polygon
          points="60,24 92,42 92,78 60,96 28,78 28,42"
          stroke="var(--tf-accent-secondary)"
          strokeWidth="0.9"
          strokeOpacity="0.4"
          strokeDasharray="6 5"
        />
        <line x1="60" y1="8" x2="60" y2="24" stroke="var(--tf-accent-primary)" strokeOpacity="0.35" />
        <line x1="106" y1="86" x2="92" y2="78" stroke="var(--tf-accent-secondary)" strokeOpacity="0.35" />
        <line x1="14" y1="86" x2="28" y2="78" stroke="var(--tf-accent-primary)" strokeOpacity="0.35" />
        <circle cx="60" cy="60" r="3" fill="var(--tf-accent-primary)" fillOpacity="0.7" />
      </svg>

      <svg
        className="tf-geo-float tf-geo-diamond hidden md:block"
        viewBox="0 0 100 100"
        fill="none"
      >
        <polygon
          points="50,6 92,50 50,94 8,50"
          stroke="var(--tf-accent-secondary)"
          strokeWidth="1"
          strokeOpacity="0.45"
        />
        <polygon
          points="50,20 78,50 50,80 22,50"
          stroke="var(--tf-accent-primary)"
          strokeWidth="0.9"
          strokeOpacity="0.38"
        />
        <line x1="50" y1="6" x2="50" y2="94" stroke="var(--tf-accent-primary)" strokeOpacity="0.22" strokeDasharray="3 4" />
        <line x1="8" y1="50" x2="92" y2="50" stroke="var(--tf-accent-secondary)" strokeOpacity="0.22" strokeDasharray="3 4" />
      </svg>

      {/* Layer 5C: Layered Animated Energy Wave Ribbons */}
      <svg
        className="tf-uni-waves"
        viewBox="0 0 1440 240"
        preserveAspectRatio="none"
        fill="none"
      >
        <defs>
          <linearGradient id="tf-wave-grad-1" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="var(--tf-accent-primary)" stopOpacity="0" />
            <stop offset="32%" stopColor="var(--tf-accent-primary)" stopOpacity="0.45" />
            <stop offset="68%" stopColor="var(--tf-accent-secondary)" stopOpacity="0.42" />
            <stop offset="100%" stopColor="var(--tf-accent-secondary)" stopOpacity="0" />
          </linearGradient>
          <linearGradient id="tf-wave-grad-2" x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="var(--tf-accent-secondary)" stopOpacity="0" />
            <stop offset="40%" stopColor="var(--tf-accent-secondary)" stopOpacity="0.3" />
            <stop offset="72%" stopColor="var(--tf-accent-primary)" stopOpacity="0.34" />
            <stop offset="100%" stopColor="var(--tf-accent-primary)" stopOpacity="0" />
          </linearGradient>
          <linearGradient id="tf-wave-fill" x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="var(--tf-accent-primary)" stopOpacity="0.1" />
            <stop offset="100%" stopColor="var(--tf-accent-secondary)" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path
          className="tf-wave-path tf-wave-slow"
          d="M0,140 C240,70 480,210 720,130 C960,50 1200,190 1440,120 L1440,240 L0,240 Z"
          fill="url(#tf-wave-fill)"
        />
        <path
          className="tf-wave-path tf-wave-mid"
          d="M0,152 C280,92 520,206 780,126 C1040,46 1260,174 1440,126"
          stroke="url(#tf-wave-grad-1)"
          strokeWidth="1.6"
        />
        <path
          className="tf-wave-path tf-wave-fast"
          d="M0,176 C220,210 500,98 760,154 C1020,210 1240,104 1440,148"
          stroke="url(#tf-wave-grad-2)"
          strokeWidth="1.2"
        />
      </svg>

      {/* Layer 6: Light streaks & depth-stratified floating particles */}
      <div className="tf-holo-streak tf-holo-streak-1" />
      <div className="tf-holo-streak tf-holo-streak-2" />

      <div className="tf-holo-particles">
        {PARTICLES.map((p, i) => (
          <span
            key={i}
            className={`tf-particle tf-particle-${p.depth}`}
            style={{
              left: p.left,
              top: p.top,
              width: `${p.size}px`,
              height: `${p.size}px`,
              animationDelay: p.delay,
              animationDuration: p.duration,
              backgroundColor:
                p.tone === 'primary'
                  ? 'var(--tf-accent-primary)'
                  : 'var(--tf-accent-secondary)',
              color:
                p.tone === 'primary'
                  ? 'var(--tf-accent-primary)'
                  : 'var(--tf-accent-secondary)',
            }}
          />
        ))}
      </div>
    </div>
  );
});
