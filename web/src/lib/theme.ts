// Design tokens for charts, which cannot read CSS variables. Mirrors styles/industry.css.
export const C = {
  bg: "#f2f2f3",
  text: "#1d1f20",
  divider: "rgba(29,31,32,0.16)",
  neutral300: "#d4d4d7",
  neutral400: "#b7b7ba",
  neutral600: "#7a7a7d",
  neutral700: "#5d5d60",
  neutral800: "#424244",
  neutral900: "#2b2b2d",
  accent: "#5980a6",
  accent300: "#b5d9fd",
  accent400: "#94bce3",
  accent500: "#749dc4",
  accent700: "#416180",
  // Charging windows: teal for "charge", amber for "avoid" (oklch in the design).
  teal: "#06726e",
  tealFill: "#9be0db",
  tealText: "#005b57",
  tealMark: "#14938d",
  amber: "#ce871b",
  amberFill: "#f7d293",
  amberText: "#6f4100",
  amberLine: "#875814",
  green: "#2e9e52",
  // Fuel palette and signal scale (design 6i; oklch tokens in site.css).
  fuelNuclear: "#7b6793",
  fuelGas: "#ba7a5e",
  fuelOffshore: "#3b5e81",
  fuelOnshore: "#89b1cd",
  fuelSolar: "#e2c97d",
  fuelHydro: "#68ada8",
  fuelOther: "#a2a5aa",
  fuelImports: "#3f4348",
  sigLow: "#458b68",
  sigMid: "#c29647",
  sigHigh: "#bd6254",
} as const;

export const FONT_BODY = "Barlow, system-ui, sans-serif";
export const FONT_HEADING = "'Barlow Condensed', system-ui, sans-serif";
