import { factor } from "./frame.ts";
import { chromium } from "playwright-core";
import { readFileSync, writeFileSync } from "node:fs";
const browser = await chromium.launch({
  channel: "chrome",
  args: ["--enable-gpu"],
});
try {
  const page = await browser.newPage();
  await page.route("http://localhost/**", (r) =>
    r.fulfill({
      contentType: "text/html",
      body: "<title>WebGPU scaling</title>",
    }),
  );
  await page.goto("http://localhost/");
  const output = await page.evaluate(
    async ({ code, lower }) => {
      const adapter = await navigator.gpu?.requestAdapter({
        powerPreference: "high-performance",
      });
      if (!adapter) throw Error("No WebGPU adapter");
      const { vendor, architecture, description, device, isFallbackAdapter } =
        adapter.info;
      const gpu = await adapter.requestDevice();
      gpu.pushErrorScope("validation");
      const module = gpu.createShaderModule({ code });
      const format = "rgba8unorm";
      const pipeline = await gpu.createRenderPipelineAsync({
        layout: "auto",
        vertex: { module, entryPoint: "cube" },
        primitive: { topology: "triangle-strip", cullMode: "back" },
        fragment: {
          module,
          entryPoint: "gaussian",
          targets: [
            {
              format,
              blend: {
                color: {
                  srcFactor: "src-alpha",
                  dstFactor: "one-minus-src-alpha",
                },
                alpha: { srcFactor: "one", dstFactor: "one-minus-src-alpha" },
              },
            },
          ],
        },
      });
      const sum = { srcFactor: "one", dstFactor: "one" };
      const product = { srcFactor: "zero", dstFactor: "one-minus-src" };
      const oit = await gpu.createRenderPipelineAsync({
        layout: "auto",
        vertex: { module, entryPoint: "cube" },
        primitive: { topology: "triangle-strip", cullMode: "back" },
        fragment: {
          module,
          entryPoint: "gaussianOit",
          targets: [
            { format: "rgba16float", blend: { color: sum, alpha: sum } },
            { format: "r8unorm", blend: { color: product, alpha: product } },
          ],
        },
      });
      const layerUsage =
        GPUTextureUsage.RENDER_ATTACHMENT | GPUTextureUsage.TEXTURE_BINDING;
      const accum = gpu.createTexture({
        size: [1280, 720],
        format: "rgba16float",
        usage: layerUsage,
      });
      const reveal = gpu.createTexture({
        size: [1280, 720],
        format: "r8unorm",
        usage: layerUsage,
      });
      const composite = await gpu.createRenderPipelineAsync({
        layout: "auto",
        vertex: { module, entryPoint: "fullscreen" },
        fragment: {
          module,
          entryPoint: "composite",
          targets: [
            {
              format,
              blend: {
                color: {
                  srcFactor: "src-alpha",
                  dstFactor: "one-minus-src-alpha",
                },
                alpha: { srcFactor: "one", dstFactor: "one-minus-src-alpha" },
              },
            },
          ],
        },
      });
      const texture = gpu.createTexture({
        size: [1280, 720],
        format,
        usage: GPUTextureUsage.RENDER_ATTACHMENT,
      });
      const view = texture.createView();
      const cam = gpu.createBuffer({
        size: 64,
        usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST,
      });
      const tracks = gpu.createBuffer({
        size: 48 * 1024,
        usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST,
      });
      gpu.queue.writeBuffer(
        cam,
        0,
        new Float32Array([
          0, 0, 5200, 1, 1, 0, 0, 1.125, 0, 1, 0, 2, 0, 0, -1, 5200,
        ]),
      );
      const group = gpu.createBindGroup({
        layout: pipeline.getBindGroupLayout(0),
        entries: [cam, tracks].map((buffer, binding) => ({
          binding,
          resource: { buffer },
        })),
      });
      const layerGroup = gpu.createBindGroup({
        layout: oit.getBindGroupLayout(0),
        entries: [cam, tracks].map((buffer, binding) => ({
          binding,
          resource: { buffer },
        })),
      });
      const compositeGroup = gpu.createBindGroup({
        layout: composite.getBindGroupLayout(0),
        entries: [
          { binding: 2, resource: accum.createView() },
          { binding: 3, resource: reveal.createView() },
        ],
      });
      const accumView = accum.createView(),
        revealView = reveal.createView();
      const results = [];
      for (const count of [25, 100, 400, 1024]) {
        const input = [];
        for (let i = 0; i < count; i++) {
          const n = Math.sqrt(count);
          input.push(
            (((i % n) + 0.5) / n - 0.5) * 7000,
            ((Math.floor(i / n) + 0.5) / n - 0.5) * 4000,
            500,
            +(i % 10 === 0),
            ...lower, 0, 0,
          );
        }
        const states = new Float32Array(input);
        const sorted = (encoder) => {
          const pass = encoder.beginRenderPass({
            colorAttachments: [
              { view, clearValue: [0, 0, 0, 1], loadOp: "clear", storeOp: "store" },
            ],
          });
          pass.setPipeline(pipeline);
          pass.setBindGroup(0, group);
          pass.draw(14, count);
          pass.end();
        };
        // Order independent: volumes into two layers, then one fullscreen composite.
        const layered = (encoder) => {
          const volumes = encoder.beginRenderPass({
            colorAttachments: [
              { view: accumView, clearValue: [0, 0, 0, 0], loadOp: "clear", storeOp: "store" },
              { view: revealView, clearValue: [1, 0, 0, 0], loadOp: "clear", storeOp: "store" },
            ],
          });
          volumes.setPipeline(oit);
          volumes.setBindGroup(0, layerGroup);
          volumes.draw(14, count);
          volumes.end();
          const pass = encoder.beginRenderPass({
            colorAttachments: [
              { view, clearValue: [0, 0, 0, 1], loadOp: "clear", storeOp: "store" },
            ],
          });
          pass.setPipeline(composite);
          pass.setBindGroup(0, compositeGroup);
          pass.draw(3);
          pass.end();
        };
        const measure = async (record) => {
          const samples = [];
          for (let i = -10; i < 100; i++) {
            const start = performance.now();
            gpu.queue.writeBuffer(tracks, 0, states);
            const encoder = gpu.createCommandEncoder();
            record(encoder);
            gpu.queue.submit([encoder.finish()]);
            await gpu.queue.onSubmittedWorkDone();
            if (i >= 0) samples.push(performance.now() - start);
          }
          samples.sort((a, b) => a - b);
          return [+samples[49].toFixed(3), +samples[94].toFixed(3)];
        };
        const [median, p95] = await measure(sorted);
        const [oitMedian, oitP95] = await measure(layered);
        results.push({
          count,
          median_ms: median,
          p95_ms: p95,
          oit_median_ms: oitMedian,
          oit_p95_ms: oitP95,
        });
      }
      const error = await gpu.popErrorScope();
      if (error) throw Error(error.message);
      return {
        adapter: {
          vendor,
          architecture,
          description,
          device,
          isFallbackAdapter,
        },
        resolution: [1280, 720],
        samples: 100,
        results,
      };
    },
    { code: readFileSync("gaussian.wgsl", "utf8"), lower: factor([2400, 0, 0, 1500, 0, 600]) },
  );
  const report = JSON.stringify(
    { ...output, chrome: browser.version() },
    null,
    2,
  );
  console.log(report);
  writeFileSync("benchmark-results.json", report + "\n");
} finally {
  await browser.close();
}
