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
          0, 0, 5200, 1, 1, 0, 0, 1.125, 0, 1, 0, 2, 0, 0, -1, 0,
        ]),
      );
      const group = gpu.createBindGroup({
        layout: pipeline.getBindGroupLayout(0),
        entries: [cam, tracks].map((buffer, binding) => ({
          binding,
          resource: { buffer },
        })),
      });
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
        const states = new Float32Array(input),
          samples = [];
        for (let i = -10; i < 100; i++) {
          const start = performance.now();
          gpu.queue.writeBuffer(tracks, 0, states);
          const encoder = gpu.createCommandEncoder();
          const pass = encoder.beginRenderPass({
            colorAttachments: [
              {
                view,
                clearValue: [0, 0, 0, 1],
                loadOp: "clear",
                storeOp: "store",
              },
            ],
          });
          pass.setPipeline(pipeline);
          pass.setBindGroup(0, group);
          pass.draw(14, count);
          pass.end();
          gpu.queue.submit([encoder.finish()]);
          await gpu.queue.onSubmittedWorkDone();
          if (i >= 0) samples.push(performance.now() - start);
        }
        samples.sort((a, b) => a - b);
        results.push({
          count,
          median_ms: +samples[49].toFixed(3),
          p95_ms: +samples[94].toFixed(3),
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
