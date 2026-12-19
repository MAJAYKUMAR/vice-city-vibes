import io, os, zipfile, modal
try:
    from fastapi import Request
except ImportError:
    Request = object

app = modal.App("cctv-esrgan")

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("curl", "ffmpeg", "libgl1", "libglib2.0-0")
    .pip_install("torch==2.3.1", "torchvision==0.18.1",
                 index_url="https://download.pytorch.org/whl/cu121")
    .pip_install("numpy<2", "opencv-python-headless", "pillow", "fastapi[standard]>=0.110")
    .run_commands(
        "mkdir -p /weights && curl -L -o /weights/RealESRGAN_x2plus.pth "
        "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth "
        "&& ls -lh /weights"
    )
)

# --- RRDBNet (Real-ESRGAN architecture, implemented directly to avoid basicsr) ---
try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ImportError:  # local entrypoint machine has no torch; remote image does
    torch = None

    class _DummyNN:
        class Module:
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None

    nn = _DummyNN()
    F = None


def make_layer(block, n_layers, **kw):
    return nn.Sequential(*[block(**kw) for _ in range(n_layers)])


class ResidualDenseBlock(nn.Module):
    def __init__(self, num_feat=64, num_grow_ch=32):
        super().__init__()
        self.conv1 = nn.Conv2d(num_feat, num_grow_ch, 3, 1, 1)
        self.conv2 = nn.Conv2d(num_feat + num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv3 = nn.Conv2d(num_feat + 2 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv4 = nn.Conv2d(num_feat + 3 * num_grow_ch, num_grow_ch, 3, 1, 1)
        self.conv5 = nn.Conv2d(num_feat + 4 * num_grow_ch, num_feat, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

    def forward(self, x):
        x1 = self.lrelu(self.conv1(x))
        x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
        x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
        x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
        x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
        return x5 * 0.2 + x


class RRDB(nn.Module):
    def __init__(self, num_feat, num_grow_ch=32):
        super().__init__()
        self.rdb1 = ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb2 = ResidualDenseBlock(num_feat, num_grow_ch)
        self.rdb3 = ResidualDenseBlock(num_feat, num_grow_ch)

    def forward(self, x):
        out = self.rdb1(x)
        out = self.rdb2(out)
        out = self.rdb3(out)
        return out * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, num_in_ch=3, num_out_ch=3, scale=2, num_feat=64,
                 num_block=23, num_grow_ch=32):
        super().__init__()
        self.scale = scale
        self.conv_first = nn.Conv2d(num_in_ch, num_feat, 3, 1, 1)
        self.body = make_layer(RRDB, num_block, num_feat=num_feat, num_grow_ch=num_grow_ch)
        self.conv_body = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up1 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_up2 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_hr = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
        self.conv_last = nn.Conv2d(num_feat, num_out_ch, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

    def forward(self, x):
        feat = self.conv_first(x)
        body_feat = self.conv_body(self.body(feat))
        feat = feat + body_feat
        feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
        feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
        out = self.conv_last(self.lrelu(self.conv_hr(feat)))
        return out


@app.function(image=modal.Image.debian_slim(python_version="3.11").pip_install("fastapi[standard]>=0.110"), timeout=120, scaledown_window=60)
@modal.fastapi_endpoint(method="GET")
def health():
    return {"status": "ok", "app": "cctv-esrgan", "model": "RealESRGAN_x2plus"}


@app.function(image=image, gpu="T4", timeout=1800, scaledown_window=60, max_containers=1)
@modal.fastapi_endpoint(method="POST")
async def upscale(request: Request):
    from fastapi import Request, Response
    try:
        return await _upscale_impl(request)
    except Exception:
        import traceback
        tb = traceback.format_exc()
        print(tb, flush=True)
        return Response(content=tb, media_type="text/plain", status_code=500)


async def _upscale_impl(request):
    from fastapi import Response
    zip_bytes = await request.body()
    import time
    import numpy as np
    import cv2

    t0 = time.time()
    print("GPU:", torch.cuda.get_device_name(0), flush=True)
    model = RRDBNet(num_in_ch=12, scale=2)
    sd = torch.load("/weights/RealESRGAN_x2plus.pth", map_location="cpu")
    if "params_ema" in sd:
        sd = sd["params_ema"]
    elif "params" in sd:
        sd = sd["params"]
    model.load_state_dict(sd, strict=True)
    model = model.cuda().eval().half()

    zin = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = sorted(zin.namelist())
    print(f"{len(names)} frames", flush=True)
    out_buf = io.BytesIO()
    zout = zipfile.ZipFile(out_buf, "w", zipfile.ZIP_STORED)

    B = 8
    with torch.no_grad():
        for i in range(0, len(names), B):
            batch_names = names[i:i + B]
            imgs = []
            for n in batch_names:
                arr = np.frombuffer(zin.read(n), np.uint8)
                img = cv2.imdecode(arr, cv2.IMREAD_COLOR)  # BGR
                img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                imgs.append(img)
            t = torch.from_numpy(np.stack(imgs)).permute(0, 3, 1, 2).float().cuda().half() / 255.0
            out = model(torch.nn.functional.pixel_unshuffle(t, 2)).clamp(0, 1)
            out = (out.float().permute(0, 2, 3, 1).cpu().numpy() * 255.0).round().astype(np.uint8)
            for n, o in zip(batch_names, out):
                bgr = cv2.cvtColor(o, cv2.COLOR_RGB2BGR)
                ok, enc = cv2.imencode(".png", bgr)
                zout.writestr(n, enc.tobytes())
            if i % 80 == 0:
                print(f"{i}/{len(names)} {time.time()-t0:.1f}s", flush=True)
    zout.close()
    print(f"done {len(names)} frames in {time.time()-t0:.1f}s", flush=True)
    return Response(content=out_buf.getvalue(), media_type="application/zip")


