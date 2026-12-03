// SVG -> PNG with resvg (WebAssembly) and bundled Noto fonts; the math font
// supplies the arrows and "≈" that Noto Sans lacks.
import { initWasm, Resvg } from '@resvg/resvg-wasm';
import wasm from '@resvg/resvg-wasm/index_bg.wasm';
import bold from '@expo-google-fonts/noto-sans/700Bold/NotoSans_700Bold.ttf';
import regular from '@expo-google-fonts/noto-sans/400Regular/NotoSans_400Regular.ttf';
import math from '@expo-google-fonts/noto-sans-math/400Regular/NotoSansMath_400Regular.ttf';

let ready: Promise<void> | null = null;
const fonts = [regular, bold, math].map((f) => new Uint8Array(f));

export async function drawPng(svg: string): Promise<Uint8Array> {
  ready ??= initWasm(wasm);
  await ready;
  const resvg = new Resvg(svg, { font: { fontBuffers: fonts, defaultFontFamily: 'Noto Sans' } });
  try {
    return resvg.render().asPng();
  } finally {
    resvg.free();
  }
}
