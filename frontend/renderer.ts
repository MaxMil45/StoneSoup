import shader from "./gaussian.wgsl?raw";
import { cam, cameraAxes, pos } from "./camera.ts";
import { type ViewerRenderer } from "./controller.ts";
import { canvas, showFailure, showScale } from "./dom.ts";
import { type Frame } from "./history.ts";
import { buildScene, lines, scene, tracks, values } from "./scene.ts";
import { state } from "./state.ts";

export async function createWebGPURenderer(
  onLost?: (reason: string) => void,
): Promise<ViewerRenderer> {
  const adapter = await navigator.gpu?.requestAdapter();
  if (!adapter)
    throw Error("this browser has no WebGPU. Use Chrome or Edge for 3D");
  const device = await adapter.requestDevice();
  let lost = false;
  device.lost.then((info) => {
    lost = true;
    const message = "WebGPU device lost (" + info.reason + ")" + (info.message ? " " + info.message : "");
    if (onLost) onLost(message);
    else showFailure(message);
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
    mesh = buffer(lines.byteLength, GPUBufferUsage.VERTEX),
    screen = buffer(32, GPUBufferUsage.UNIFORM);

  const uniforms = new Float32Array(16);
  const screenData = new Float32Array(8);
  let sceneDirty = true, lastYaw = NaN, lastPitch = NaN, lastRange = NaN,
    lastTarget = cam.target, lastWidth = 0, lastHeight = 0, lastTruth = state.showTruth, lastDetections = state.showDetections,
    lastTrails = state.trails, lastFollow = state.following;
  // "grid" draws lines, "cloud" blends sorted volumes, "oit" writes the two order-independent layers.
  async function pipeline(kind: "grid" | "cloud" | "oit") {
    const grid = kind === "grid"; // One instance per segment: two ends of a position and a colour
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
                arrayStride: 56,
                stepMode: "instance",
                attributes: [0, 28].flatMap((offset, i) => [
                  { shaderLocation: 2 * i, offset, format: "float32x3" as const },
                  { shaderLocation: 2 * i + 1, offset: offset + 12, format: "float32x4" as const },
                ]),
              },
            ]
          : [],
      },
      primitive: grid
        ? { topology: "triangle-strip" }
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
      entries: [
        { binding: 0, resource: { buffer: camera } },
        grid ? { binding: 4, resource: { buffer: screen } } : { binding: 1, resource: { buffer: data } },
      ],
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
  const backdropPipeline = await device.createRenderPipelineAsync({
    layout: "auto",
    vertex: { module, entryPoint: "fullscreen" },
    fragment: { module, entryPoint: "backdrop", targets: [{ format }] },
  });
  const backdrop = device.createBindGroup({
    layout: backdropPipeline.getBindGroupLayout(0),
    entries: [camera, screen].map((buffer, i) => ({ binding: 4 * i, resource: { buffer } })),
  });
  const still = matchMedia("(prefers-reduced-motion: reduce)");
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

  return {
    get lost() {
      return lost;
    },
    render(frame: Frame | undefined, now: number, forceScene: boolean) {
      if (forceScene) sceneDirty = true;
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
          h !== lastHeight || state.showTruth !== lastTruth || state.showDetections !== lastDetections || state.trails !== lastTrails ||
          state.following !== lastFollow) {
        const { horizontal, vertical, forward } = cameraAxes();
        cam.right = horizontal;
        cam.up = vertical;
        const focus = frame?.tracks.find((t) => t.id === state.selected);
        if (state.following && focus) cam.target = pos(focus.mean);
        const eye = cam.target.map((x, i) => x - cam.range * forward[i]);
        const focal = Math.min(w, h) * 1.03;
        uniforms.set(eye);
        // Adding a little of the forward axis shifts the picture after the perspective divide.
        uniforms.set(cam.right.map((v, i) => v + (forward[i] * cam.shift[0]) / focal), 4);
        uniforms[7] = (2 * focal) / w;
        uniforms.set(cam.up.map((v, i) => v + (forward[i] * cam.shift[1]) / focal), 8);
        uniforms[11] = (2 * focal) / h;
        uniforms.set(forward, 12);
        uniforms[15] = cam.range; // The shader weights volumes by distance relative to this
        showScale(focal / cam.range);
        const { offset, gridChanged } = buildScene(frame, focus, w, h, eye, forward, focal);
        if (gridChanged) device.queue.writeBuffer(mesh, 0, lines, 0, scene.fixed);
        screenData[0] = canvas.width;
        screenData[1] = canvas.height;
        screenData[2] = 0.55 * dpr;
        screenData[3] = 0;
        screenData[4] = cam.origin[0];
        screenData[5] = cam.origin[1];
        screenData[6] = 0;
        screenData[7] = scene.reach;
        device.queue.writeBuffer(screen, 0, screenData);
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
        lastDetections = state.showDetections;
        lastTrails = state.trails;
        lastFollow = state.following;
        sceneDirty = false;
      }
      uniforms[3] = still.matches ? 0 : now * 0.001;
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
      pass.setPipeline(backdropPipeline);
      pass.setBindGroup(0, backdrop);
      pass.draw(3);
      grid(pass);
      pass.setVertexBuffer(0, mesh);
      pass.draw(4, scene.fixed / 14);
      // Trails, truth and markers go over the volumes, so an error stays visible inside a large one.
      const marks = (over: GPURenderPassEncoder) => {
        grid(over);
        over.setVertexBuffer(0, mesh);
        over.draw(4, (scene.lineSize - scene.fixed) / 14, 0, scene.fixed / 14);
      };
      if (!tracks.length || !layers) {
        if (tracks.length) {
          clouds(pass);
          pass.draw(14, tracks.length);
        }
        marks(pass);
      }
      pass.end();
      if (tracks.length && layers && compositePipeline) {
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
        marks(composite);
        composite.end();
      }
      device.queue.submit([encoder.finish()]);
    },
  };
}
