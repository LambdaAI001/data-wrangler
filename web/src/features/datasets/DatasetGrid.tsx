/**
 * Sample rows in a canvas data grid. Loaded lazily (React.lazy) because glide-data-grid is
 * large; see SampleGrid in DatasetDetailPage.
 */
import "@glideapps/glide-data-grid/dist/index.css";

import {
  DataEditor,
  type GridCell,
  GridCellKind,
  type GridColumn,
  GridColumnIcon,
  type Item,
  type Theme,
} from "@glideapps/glide-data-grid";
import { useCallback, useMemo } from "react";

import type { ProfileColumn } from "../../api/types";
import { useTheme } from "@/lib/theme";
import { dtypeMeta, formatCell, gridColumnWidth } from "./format";

// Canvas colours can't read CSS variables, so these mirror the theme tokens in styles.css.
const FONT = '"Geist Variable", ui-sans-serif, system-ui, sans-serif';

const LIGHT: Partial<Theme> = {
  accentColor: "#0049ad",
  accentLight: "rgba(0, 73, 173, 0.10)",
  accentFg: "#ffffff",
  textDark: "#101828",
  textMedium: "#5c6472",
  textLight: "#8a919e",
  textHeader: "#5c6472",
  textHeaderSelected: "#ffffff",
  bgIconHeader: "#5c6472",
  fgIconHeader: "#ffffff",
  bgCell: "#ffffff",
  bgCellMedium: "#f8fafc",
  bgHeader: "#f2f5f9",
  bgHeaderHasFocus: "#e7f1ff",
  bgHeaderHovered: "#e7f1ff",
  bgBubble: "#f2f5f9",
  bgBubbleSelected: "#ffffff",
  bgSearchResult: "#fff4d6",
  borderColor: "rgba(16, 24, 40, 0.08)",
  horizontalBorderColor: "rgba(16, 24, 40, 0.06)",
  drilldownBorder: "rgba(16, 24, 40, 0.12)",
  linkColor: "#0049ad",
  fontFamily: FONT,
  headerFontStyle: "600 12px",
  baseFontStyle: "13px",
};

const DARK: Partial<Theme> = {
  accentColor: "#69a6f8",
  accentLight: "rgba(105, 166, 248, 0.16)",
  accentFg: "#070f21",
  textDark: "#eff2f6",
  textMedium: "#9ea5b2",
  textLight: "#7b8494",
  textHeader: "#9ea5b2",
  textHeaderSelected: "#070f21",
  bgIconHeader: "#9ea5b2",
  fgIconHeader: "#111723",
  bgCell: "#111723",
  bgCellMedium: "#151c29",
  bgHeader: "#1b222e",
  bgHeaderHasFocus: "#1c293f",
  bgHeaderHovered: "#1c293f",
  bgBubble: "#1f2635",
  bgBubbleSelected: "#111723",
  bgSearchResult: "#3a3115",
  borderColor: "rgba(255, 255, 255, 0.08)",
  horizontalBorderColor: "rgba(255, 255, 255, 0.06)",
  drilldownBorder: "rgba(255, 255, 255, 0.14)",
  linkColor: "#69a6f8",
  fontFamily: FONT,
  headerFontStyle: "600 12px",
  baseFontStyle: "13px",
};

function headerIcon(dtype: string): GridColumnIcon {
  switch (dtypeMeta(dtype).label) {
    case "Number":
      return GridColumnIcon.HeaderNumber;
    case "Boolean":
      return GridColumnIcon.HeaderBoolean;
    case "Date/time":
      return GridColumnIcon.HeaderDate;
    case "Duration":
      return GridColumnIcon.HeaderTime;
    case "Category":
      return GridColumnIcon.HeaderArray;
    default:
      return GridColumnIcon.HeaderString;
  }
}

const ROW_HEIGHT = 34;
const HEADER_HEIGHT = 36;

export interface DatasetGridProps {
  columns: ProfileColumn[];
  rows: Record<string, unknown>[];
}

export default function DatasetGrid({ columns, rows }: DatasetGridProps) {
  const { resolvedTheme } = useTheme();
  const gridColumns = useMemo<GridColumn[]>(
    () =>
      columns.map((c) => ({
        id: c.name,
        title: c.name,
        icon: headerIcon(c.dtype),
        width: gridColumnWidth(c.name, rows.map((r) => r[c.name])),
      })),
    [columns, rows],
  );
  const numeric = useMemo(() => columns.map((c) => dtypeMeta(c.dtype).label === "Number"), [columns]);

  const getCellContent = useCallback(
    ([col, row]: Item): GridCell => {
      const column = columns[col];
      const value = column ? rows[row]?.[column.name] : undefined;
      const text = formatCell(value);
      const missing = value === null || value === undefined;
      return {
        kind: GridCellKind.Text,
        data: text,
        displayData: missing ? "null" : text,
        allowOverlay: true,
        readonly: true,
        contentAlign: numeric[col] ? "right" : "left",
        themeOverride: missing ? { textDark: resolvedTheme === "dark" ? "#5d6575" : "#a3a9b4" } : undefined,
      };
    },
    [columns, rows, numeric, resolvedTheme],
  );

  const height = Math.min(480, HEADER_HEIGHT + rows.length * ROW_HEIGHT + 2);

  return (
    <div className="overflow-hidden rounded-xl border">
      <DataEditor
        columns={gridColumns}
        rows={rows.length}
        getCellContent={getCellContent}
        getCellsForSelection
        theme={resolvedTheme === "dark" ? DARK : LIGHT}
        rowHeight={ROW_HEIGHT}
        headerHeight={HEADER_HEIGHT}
        rowMarkers="number"
        smoothScrollX
        smoothScrollY
        width="100%"
        height={height}
        keybindings={{ search: true, copy: true, selectAll: true }}
      />
    </div>
  );
}
