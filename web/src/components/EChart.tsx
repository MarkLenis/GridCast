import { useEffect, useRef } from "react";
import * as echarts from "echarts/core";
import { BarChart, LineChart } from "echarts/charts";
import { GridComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, TooltipComponent } from "echarts/components";
import { SVGRenderer } from "echarts/renderers";
import type { EChartsCoreOption } from "echarts/core";

echarts.use([LineChart, BarChart, GridComponent, TooltipComponent, MarkAreaComponent, MarkLineComponent, MarkPointComponent, SVGRenderer]);

export type Option = EChartsCoreOption;

/** An ECharts chart that follows its container's width. */
export function EChart({
  option,
  height,
  label,
  onHover,
}: {
  option: Option;
  height: number;
  label: string;
  onHover?: (index: number | null) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const hover = useRef(onHover);
  hover.current = onHover;

  useEffect(() => {
    if (!ref.current) return;
    const instance = echarts.init(ref.current, undefined, { renderer: "svg" });
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(ref.current);
    instance.on("updateAxisPointer", (event: unknown) => {
      const info = (event as { axesInfo?: { value: number }[] }).axesInfo?.[0];
      hover.current?.(info ? Math.round(Number(info.value)) : null);
    });
    instance.getZr().on("globalout", () => hover.current?.(null));
    return () => {
      resize.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption(option, { notMerge: true });
  }, [option]);

  return <div ref={ref} className="chart" style={{ height }} role="img" aria-label={label} />;
}
