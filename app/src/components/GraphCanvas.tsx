import { useEffect, useRef } from "react";

export interface VisualNode {
  id: string;
  label: string;
  kind: "table" | "metric" | "caliber" | "column";
  detail?: string;
}

export interface VisualLink { source: string; target: string; }

const colors: Record<VisualNode["kind"], string> = {
  table: "#215f43", metric: "#557b16", caliber: "#9ebd4d", column: "#8a968e",
};

export function GraphCanvas({ nodes, links, active = true }: { nodes: VisualNode[]; links: VisualLink[]; active?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;
    const draw = () => {
      if (!active) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      const scale = window.devicePixelRatio || 1;
      canvas.width = Math.max(1, rect.width * scale);
      canvas.height = Math.max(1, rect.height * scale);
      const context = canvas.getContext("2d");
      if (!context) return;
      context.scale(scale, scale);
      context.clearRect(0, 0, rect.width, rect.height);
      const centerX = rect.width / 2;
      const centerY = rect.height / 2;
      const radius = Math.max(80, Math.min(rect.width, rect.height) * 0.36);
      const positions = new Map(nodes.map((node, index) => {
        const angle = (Math.PI * 2 * index / Math.max(nodes.length, 1)) - Math.PI / 2;
        return [node.id, {
          x: centerX + Math.cos(angle) * radius,
          y: centerY + Math.sin(angle) * radius,
        }];
      }));
      context.strokeStyle = "#c7cec6";
      context.lineWidth = 1;
      links.forEach((link) => {
        const source = positions.get(link.source); const target = positions.get(link.target);
        if (!source || !target) return;
        context.beginPath(); context.moveTo(source.x, source.y); context.lineTo(target.x, target.y); context.stroke();
      });
      nodes.forEach((node) => {
        const position = positions.get(node.id); if (!position) return;
        context.beginPath(); context.arc(position.x, position.y, 9, 0, Math.PI * 2);
        context.fillStyle = colors[node.kind]; context.fill();
        context.font = "600 11px Segoe UI"; context.fillStyle = "#27312b";
        context.textAlign = "center"; context.fillText(node.label.slice(0, 24), position.x, position.y + 26);
      });
    };
    const firstFrame = window.requestAnimationFrame(draw);
    const delayedDraw = window.setTimeout(draw, 120);
    const observer = new ResizeObserver(draw); observer.observe(canvas);
    window.addEventListener("resize", draw);
    return () => {
      window.cancelAnimationFrame(firstFrame);
      window.clearTimeout(delayedDraw);
      observer.disconnect();
      window.removeEventListener("resize", draw);
    };
  }, [nodes, links, active]);

  return <div className="graph-stage">
    <canvas ref={canvasRef} aria-label="关系图谱画布" />
    <div className="graph-node-list" aria-label="图谱节点列表">
      {nodes.map((node) => <span key={node.id}><i style={{ background: colors[node.kind] }} />{node.label}{node.detail ? ` · ${node.detail}` : ""}</span>)}
    </div>
  </div>;
}
