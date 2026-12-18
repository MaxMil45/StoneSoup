import shader from "./gaussian.wgsl?raw";
import { cam, cameraAxes, fit, pos, reset } from "./camera.ts";
import { connect } from "./connection.ts";
import { button, canvas, el, showFailure, slider } from "./dom.ts";
import { type Frame, review } from "./history.ts";
import { inspect } from "./inspector.ts";
import { isDemo, nameOf } from "./metadata.ts";
import { playback } from "./playback.ts";
import { buildScene, lines, scene, tracks, values } from "./scene.ts";
import { history, state } from "./state.ts";

let endTimer = 0;

export async function start() {
  const adapter = await navigator.gpu?.requestAdapter();
  if (!adapter)
    throw Error("WebGPU unavailable · Use a WebGPU-enabled browser");
  const device = await adapter.requestDevice();
  let lost = false;
  device.lost.then((info) => {
    lost = true;
    showFailure("WebGPU device lost (" + info.reason + ") " + info.message);
  });
  device.addEventListener("uncapturederror", (event) =>
    showFailure(event.error.message),
  );
  const ctx = canvas.getContext("webgpu")!;
  const format = navigator.gpu.getPreferredCanvasFormat();
  ctx.configure({ device, format, alphaMode: "opaque" });
  const module = device.createShaderModule({ code: shader });
  for (const m of (await module.getCompilationInfo()).messages)
    if (m.type === "error") throw Error(m.lineNum + " " + m.message);
  const buffer = (size: number, usage: number) =>
    device.createBuffer({ size, usage: usage | GPUBufferUsage.COPY_DST });
  const camera = buffer(64, GPUBufferUsage.UNIFORM),
    data = buffer(48 * 1024, GPUBufferUsage.STORAGE),
    mesh = buffer(lines.byteLength, GPUBufferUsage.VERTEX);

  const uniforms = new Float32Array(16);
  const sorted: number[] = [];
  let lastEvents = "";
  let sceneDirty = true, lastYaw = NaN, lastPitch = NaN, lastRange = NaN,
    lastTarget = cam.target, lastWidth = 0, lastHeight = 0, lastTruth = state.showTruth,
    lastTrails = state.trails, lastFollow = state.following;
  // "grid" draws lines, "cloud" blends sorted volumes, "oit" writes the two order-independent layers.
  async function pipeline(kind: "grid" | "cloud" | "oit") {
    const grid = kind === "grid";
    const over = {
      color: { srcFactor: "src-alpha", dstFactor: "one-minus-src-alpha" },
      alpha: { srcFactor: "one", dstFactor: "one-minus-src-alpha" },
    } as const;
    const sum = { srcFactor: "one", dstFactor: "one" } as const;
    const product = { srcFactor: "zero", dstFactor: "one-minus-src" } as const;
    const pipeline = await device.createRenderPipelineAsync({
      layout: "auto",
      vertex: {
        module,
        entryPoint: grid ? "grid" : "cube",
        buffers: grid
          ? [
              {
                arrayStride: 28,
                attributes: [
                  { shaderLocation: 0, offset: 0, format: "float32x3" },
                  { shaderLocation: 1, offset: 12, format: "float32x4" },
                ],
              },
            ]
          : [],
      },
      primitive: grid
        ? { topology: "line-list" }
        : { topology: "triangle-strip", cullMode: "back" },
      fragment: {
        module,
        entryPoint: grid ? "ink" : kind === "oit" ? "gaussianOit" : "gaussian",
        targets: kind === "oit"
          ? [
              { format: "rgba16float", blend: { color: sum, alpha: sum } },
              { format: "r8unorm", blend: { color: product, alpha: product } },
            ]
          : [{ format, blend: over }],
      },
    });
    const group = device.createBindGroup({
      layout: pipeline.getBindGroupLayout(0),
      entries: (grid ? [camera] : [camera, data]).map((buffer, binding) => ({
        binding,
        resource: { buffer },
      })),
    });
    return (pass: GPURenderPassEncoder) => {
      pass.setPipeline(pipeline);
      pass.setBindGroup(0, group);
    };
  }
  // ?oit=0 keeps the depth-sorted blending for comparison.
  const oit = new URLSearchParams(location.search).get("oit") !== "0";
  const grid = await pipeline("grid"),
    clouds = await pipeline(oit ? "oit" : "cloud");
  // The layers are screen sized. composite blends them over the scene.
  const compositePipeline = oit
    ? await device.createRenderPipelineAsync({
        layout: "auto",
        vertex: { module, entryPoint: "fullscreen" },
        fragment: {
          module,
          entryPoint: "composite",
          targets: [{
            format,
            blend: {
              color: { srcFactor: "src-alpha", dstFactor: "one-minus-src-alpha" },
              alpha: { srcFactor: "one", dstFactor: "one-minus-src-alpha" },
            },
          }],
        },
      })
    : undefined;
  let layers: { accum: GPUTexture; reveal: GPUTexture; group: GPUBindGroup } | undefined;
  function resizeLayers(width: number, height: number) {
    if (!compositePipeline) return;
    layers?.accum.destroy();
    layers?.reveal.destroy();
    const usage = GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.TEXTURE_BINDING;
    const accum = device.createTexture({ size: [width, height], format: "rgba16float", usage });
    const reveal = device.createTexture({ size: [width, height], format: "r8unorm", usage });
    const group = device.createBindGroup({
      layout: compositePipeline.getBindGroupLayout(0),
      entries: [
        { binding: 2, resource: accum.createView() },
        { binding: 3, resource: reveal.createView() },
      ],
    });
    layers = { accum, reveal, group };
  }
  connect();
  const samples: number[] = [];
  let latest: Frame | undefined,
    seen = state.revision;
  let prev = performance.now(),
    acc = 0,
    old: Frame | undefined,
    oldId = 0;
  function draw(now: number) {
    if (lost) return;
    requestAnimationFrame(draw);
    try {
      drawFrame(now);
    } catch (error) {
      showFailure("Rendering failed · " + String(error));
    }
  }
  function drawFrame(now: number) {
    const dt = now - prev;
    prev = now;
    samples.push(dt);
    if (samples.length > 120) samples.shift();
    const { frames, playing } = history;
    if (playing && history.cursor < frames.length - 1) {
      acc += dt;
      history.cursor = Math.min(
        frames.length - 1,
        history.cursor + Math.floor(acc / 50),
      );
      acc %= 50;
    } else acc = 0;
    const cursor = history.cursor;
    if (playing && frames !== history.live && cursor === frames.length - 1)
      playback(false);
    const status = state.recorded
      ? history.playing
        ? "FILE ▶"
        : "FILE Ⅱ"
      : !state.connected
        ? "OFFLINE"
        : !playing
          ? "PAUSED"
          : cursor < frames.length - 1
            ? "REPLAY"
            : "● LIVE";
    if (el("status").textContent !== status) el("status").textContent = status;
    for (let i = 0; i < samples.length; i++) sorted[i] = samples[i];
    sorted.sort((a, b) => a - b);
    const perf = sorted[Math.ceil(samples.length * 0.95) - 1].toFixed(1);
    if (el("perf").textContent !== perf) el("perf").textContent = perf;
    const frame = frames[cursor];
    if (state.autoFit && frame?.tracks.length && (state.recorded || !state.metadataPending)) {
      state.autoFit = false;
      if (!isDemo()) fit(frame);
      else if (cam.baseScale !== 1) reset();
      sceneDirty = true;
    }
    if (seen !== state.revision) {
      latest = old = undefined;
      seen = state.revision;
    }
    button("live").disabled = !history.live.length;
    if (frame && !frame.tracks.some((t) => t.id === state.selected)) {
      if (!state.recorded && history.atLive && old?.tracks.some((t) => t.id === state.selected)) {
        el("ended").textContent = nameOf(state.selected) + " ended";
        clearTimeout(endTimer);
        endTimer = window.setTimeout(() => (el("ended").textContent = ""), 2500);
      }
      if (frame.tracks.length) state.selected = frame.tracks[0].id;
    }
    if (frame && (latest !== frames.at(-1) || oldId !== state.selected ||
        Boolean(old?.tracks.length) !== Boolean(frame.tracks.length))) {
      latest = frames.at(-1);
      state.peaks = frame.tracks.length ? review(frames, state.selected).peaks : [];
      const events = state.peaks
        .map(
          (p) =>
            '<span style="left:' +
            (100 * p) / Math.max(1, frames.length - 1) +
            '%"></span>',
        )
        .join("");
      if (events !== lastEvents) el("events").innerHTML = lastEvents = events;
    }
    button("previous").disabled = !state.peaks.some((i) => i < cursor);
    button("next").disabled = !state.peaks.some((i) => i > cursor);
    if (frame && (old !== frame || oldId !== state.selected)) {
      sceneDirty = true;
      inspect(frame);
      old = frame;
      oldId = state.selected;
    }
    const w = canvas.clientWidth,
      h = canvas.clientHeight,
      dpr = devicePixelRatio;
    if (!w || !h) return;
    if (
      canvas.width !== Math.round(w * dpr) ||
      canvas.height !== Math.round(h * dpr)
    ) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    if (oit && (layers?.accum.width !== canvas.width || layers?.accum.height !== canvas.height))
      resizeLayers(canvas.width, canvas.height);
    if (sceneDirty || cam.yaw !== lastYaw || cam.pitch !== lastPitch ||
        cam.range !== lastRange || cam.target !== lastTarget || w !== lastWidth ||
        h !== lastHeight || state.showTruth !== lastTruth || state.trails !== lastTrails ||
        state.following !== lastFollow) {
      const { horizontal, vertical, forward } = cameraAxes();
      cam.right = horizontal;
      cam.up = vertical;
      const focus = frame?.tracks.find((t) => t.id === state.selected);
      if (state.following && focus) cam.target = pos(focus.mean);
      const eye = cam.target.map((x, i) => x - cam.range * forward[i]);
      const focal = Math.min(w, h) * 1.03;
      uniforms.set(eye);
      uniforms[4] = cam.right[0];
      uniforms[5] = cam.right[1];
      uniforms[7] = (2 * focal) / w;
      uniforms.set(cam.up, 8);
      uniforms[11] = (2 * focal) / h;
      uniforms.set(forward, 12);
      uniforms[15] = cam.range; // The shader weights volumes by distance relative to this
      const { offset, gridChanged } = buildScene(frame, focus, w, h, eye, forward, focal);
      if (gridChanged) device.queue.writeBuffer(mesh, 0, lines, 0, scene.fixed);
      if (scene.lineSize > scene.fixed)
        device.queue.writeBuffer(mesh, scene.fixed * 4, lines, scene.fixed, scene.lineSize - scene.fixed);
      if (offset) device.queue.writeBuffer(data, 0, values, 0, offset);
      lastYaw = cam.yaw;
      lastPitch = cam.pitch;
      lastRange = cam.range;
      lastTarget = cam.target;
      lastWidth = w;
      lastHeight = h;
      lastTruth = state.showTruth;
      lastTrails = state.trails;
      lastFollow = state.following;
      sceneDirty = false;
    }
    uniforms[3] = now * 0.001;
    device.queue.writeBuffer(camera, 0, uniforms);
    const encoder = device.createCommandEncoder();
    const view = ctx.getCurrentTexture().createView();
    const pass = encoder.beginRenderPass({
      colorAttachments: [
        {
          view,
          loadOp: "clear",
          clearValue: [0.025, 0.061, 0.098, 1],
          storeOp: "store",
        },
      ],
    });
    grid(pass);
    pass.setVertexBuffer(0, mesh);
    pass.draw(scene.lineSize / 7);
    if (tracks.length && !oit) {
      clouds(pass);
      pass.draw(14, tracks.length);
    }
    pass.end();
    if (tracks.length && oit && layers && compositePipeline) {
      const volumes = encoder.beginRenderPass({
        colorAttachments: [
          { view: layers.accum.createView(), loadOp: "clear", clearValue: [0, 0, 0, 0], storeOp: "store" },
          { view: layers.reveal.createView(), loadOp: "clear", clearValue: [1, 0, 0, 0], storeOp: "store" },
        ],
      });
      clouds(volumes);
      volumes.draw(14, tracks.length);
      volumes.end();
      const composite = encoder.beginRenderPass({
        colorAttachments: [{ view, loadOp: "load", storeOp: "store" }],
      });
      composite.setPipeline(compositePipeline);
      composite.setBindGroup(0, layers.group);
      composite.draw(3);
      composite.end();
    }
    device.queue.submit([encoder.finish()]);
  }
  requestAnimationFrame(draw);
}
