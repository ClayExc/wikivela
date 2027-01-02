export function BrandMark({ size = 28 }: { size?: number }) {
  return <img src="/vela-mark.svg" alt="" width={size} height={size} style={{ colorScheme: "light" }} />;
}

export function Wordmark({ width = 110 }: { width?: number }) {
  return <img src="/wikivela.svg" width={width} alt="WikiVela" />;
}
