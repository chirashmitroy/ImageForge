import { PointerEvent as RPointerEvent, useCallback, useEffect, useRef, useState } from "react";

export type ViewMode = "slider" | "side" | "before" | "after";

interface Zoom { s: number; x: number; y: number }
const MIN = 1;
const MAX = 12;

function useZoom() {
  const [z, setZ] = useState<Zoom>({ s: 1, x: 0, y: 0 });
  const reset = useCallback(() => setZ({ s: 1, x: 0, y: 0 }), []);
  const zoomAt = useCallback((cx: number, cy: number, factor: number) => {
    setZ((p) => {
      const s = Math.min(MAX, Math.max(MIN, p.s * factor));
      if (s === p.s) return p;
      if (s === MIN) return { s, x: 0, y: 0 };
      const k = s / p.s;
      return { s, x: cx - (cx - p.x) * k, y: cy - (cy - p.y) * k };
    });
  }, []);
  const pan = useCallback((dx: number, dy: number) => setZ((p) => (p.s === MIN ? p : { ...p, x: p.x + dx, y: p.y + dy })), []);
  return { z, reset, zoomAt, pan };
}
type ZoomApi = ReturnType<typeof useZoom>;

interface PaneProps {
  zoom: ZoomApi;
  checker?: boolean;
  label?: string;
  children: (style: { transform: string }) => React.ReactNode;
  height: string;
  showControls?: boolean;
  onResize?: (w: number) => void;
}

function Pane({ zoom, checker, label, children, height, showControls = true, onResize }: PaneProps) {
  const ref = useRef<HTMLDivElement>(null);
  const drag = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoom.zoomAt(e.clientX - r.left, e.clientY - r.top, Math.exp(-e.deltaY * 0.0018));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    const ro = new ResizeObserver(() => onResize?.(el.clientWidth));
    ro.observe(el);
    return () => { el.removeEventListener("wheel", onWheel); ro.disconnect(); };
  }, [zoom, onResize]);

  const down = (e: RPointerEvent) => { drag.current = { x: e.clientX, y: e.clientY }; (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId); };
  const move = (e: RPointerEvent) => {
    if (!drag.current) return;
    zoom.pan(e.clientX - drag.current.x, e.clientY - drag.current.y);
    drag.current = { x: e.clientX, y: e.clientY };
  };
  const up = () => { drag.current = null; };

  return (
    <div ref={ref} className={`viewer ${checker ? "checker" : ""}`} style={{ height, cursor: zoom.z.s > 1 ? "grab" : "default" }}
      onPointerDown={down} onPointerMove={move} onPointerUp={up} onDoubleClick={zoom.reset}>
      {children({ transform: `translate(${zoom.z.x}px, ${zoom.z.y}px) scale(${zoom.z.s})` })}
      {label && <span className="tag" style={{ left: 10 }}>{label}</span>}
      {showControls && (
        <div className="zoombar" onPointerDown={(e) => e.stopPropagation()}>
          <button onClick={() => zoom.zoomAt((ref.current?.clientWidth ?? 0) / 2, (ref.current?.clientHeight ?? 0) / 2, 1 / 1.4)} aria-label="Zoom out">−</button>
          <span className="small muted" style={{ minWidth: 42, textAlign: "center" }}>{Math.round(zoom.z.s * 100)}%</span>
          <button onClick={() => zoom.zoomAt((ref.current?.clientWidth ?? 0) / 2, (ref.current?.clientHeight ?? 0) / 2, 1.4)} aria-label="Zoom in">+</button>
          <button onClick={zoom.reset} aria-label="Reset zoom">Fit</button>
        </div>
      )}
    </div>
  );
}

const Img = ({ src, style, alt }: { src: string; style: { transform: string }; alt: string }) => (
  <div className="xf" style={style}><img src={src} alt={alt} draggable={false} /></div>
);

interface Props {
  before: string;
  after?: string | null;
  mode: ViewMode;
  height?: string;
}

/** Before/after viewer with shared zoom + pan, checkerboard transparency and a draggable divider. */
export function ImageViewer({ before, after, mode, height = "min(64vh, 700px)" }: Props) {
  const zoom = useZoom();
  const [pos, setPos] = useState(50);
  const width = useRef(1);
  const hasAfter = Boolean(after);

  useEffect(() => { zoom.reset(); }, [before, after, mode]); // eslint-disable-line react-hooks/exhaustive-deps

  const onResize = useCallback((w: number) => { width.current = w; }, []);

  if (mode === "side" && hasAfter) {
    return (
      <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
        <Pane zoom={zoom} label="Before" height={height} onResize={onResize}>{(st) => <div className="layer"><Img src={before} style={st} alt="Original" /></div>}</Pane>
        <Pane zoom={zoom} checker label="After" height={height} showControls={false}>{(st) => <div className="layer"><Img src={after!} style={st} alt="Transparent result" /></div>}</Pane>
      </div>
    );
  }
  if (mode === "after" && hasAfter) {
    return <Pane zoom={zoom} checker label="After" height={height}>{(st) => <div className="layer"><Img src={after!} style={st} alt="Transparent result" /></div>}</Pane>;
  }
  if (mode === "slider" && hasAfter) {
    const startDrag = (e: RPointerEvent) => {
      e.stopPropagation();
      const el = (e.currentTarget as HTMLElement).parentElement!;
      const rect = el.getBoundingClientRect();
      const target = e.currentTarget as HTMLElement;
      target.setPointerCapture(e.pointerId);
      const move = (ev: PointerEvent) => setPos(Math.min(100, Math.max(0, ((ev.clientX - rect.left) / rect.width) * 100)));
      const up = () => { target.removeEventListener("pointermove", move); target.removeEventListener("pointerup", up); };
      target.addEventListener("pointermove", move);
      target.addEventListener("pointerup", up);
    };
    return (
      <Pane zoom={zoom} height={height} onResize={onResize}>
        {(st) => (
          <>
            <div className="layer"><Img src={before} style={st} alt="Original" /></div>
            <div className="layer checker" style={{ clipPath: `inset(0 0 0 ${pos}%)` }}><Img src={after!} style={st} alt="Transparent result" /></div>
            <span className="tag" style={{ left: 10 }}>Before</span>
            <span className="tag" style={{ right: 10 }}>After</span>
            <div className="divider" style={{ left: `${pos}%` }} onPointerDown={startDrag} role="slider" aria-label="Before and after divider" aria-valuenow={Math.round(pos)} />
          </>
        )}
      </Pane>
    );
  }
  return (
    <Pane zoom={zoom} label={hasAfter ? "Before" : "Original"} height={height}>
      {(st) => <div className="layer"><Img src={before} style={st} alt="Original" /></div>}
    </Pane>
  );
}
