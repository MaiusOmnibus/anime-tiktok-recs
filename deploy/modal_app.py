"""Runs Clipper on Modal: `modal deploy deploy/modal_app.py` with CLIPPER_PASSWORD set.

One small container is always on for the dashboard, the scheduler and the worker. It reserves an eighth of a
core and may use up to four while it makes clips; Modal bills the seconds and cores really used.

Files live on a Modal Volume. SQLite cannot, so persist.py works on the container's own disk and copies.
During an update or a move to another machine two containers can exist for a moment. The lease below lets
only the newest one work, so nothing is posted twice and no old copy overwrites a newer one.
"""
import time, uuid
import modal

HERE = modal.is_local()
app = modal.App("clipper")
volume = modal.Volume.from_name("clipper-data", create_if_missing=True)
lease = modal.Dict.from_name("clipper-lease", create_if_missing=True)
image = modal.Image.from_dockerfile("Dockerfile", context_dir=".").env({
    "CLIPPER_HOME": "/data", "CLIPPER_DB": "/live", "CLIPPER_THREADS": "4", "PYTHONPATH": "/app",
    # Modal list prices: $0.0473 per core hour, $0.0080 per GiB hour. A job uses about 2 cores and 3 GiB.
    "CLIPPER_HOUR_COST": "0.12", "CLIPPER_MONTH_COST": "8", "CLIPPER_BUDGET": "25"}) if HERE else None
secret = modal.Secret.from_local_environ(["CLIPPER_PASSWORD"]) if HERE else modal.Secret.from_dict({})


@app.cls(image=image, volumes={"/data": volume}, secrets=[secret], cpu=(0.125, 4.0), memory=(768, 8192),
         min_containers=1, max_containers=1, timeout=24 * 3600, startup_timeout=600)
@modal.concurrent(max_inputs=100)
class Clipper:
    @modal.enter()
    def up(self):
        import threading
        from clipper import persist, server
        self.id, self.server, self.lost = uuid.uuid4().hex, server, False
        old = lease.get("owner")
        lease["owner"] = self.id
        if old and time.time() - lease.get("beat", 0) < 90:          # wait until the other container has written its last state
            for _ in range(45):
                if lease.get("released") == old:
                    break
                time.sleep(1)
        lease["taken"] = self.id                                     # from here on a late save by the old one is refused
        volume.reload()

        def commit():
            if lease.get("owner") != self.id:
                raise RuntimeError("another container took over")
            volume.commit()
        persist.commit, persist.allowed = commit, lambda: lease.get("owner") == self.id
        persist.restore()
        server.start()
        lease["beat"] = time.time()
        threading.Thread(target=self.watch, daemon=True).start()

    def watch(self):
        while not self.server.STOP.wait(5):
            try:
                if lease.get("owner") != self.id:
                    self.finish()
                    return
                lease["beat"] = time.time()
            except Exception as e:
                print("[lease]", e, flush=True)

    def finish(self):
        """The newer container is waiting for this last save."""
        if not self.lost:
            self.lost = True
            from clipper import persist
            persist.commit, persist.allowed = volume.commit, lambda: lease.get("taken") == self.id
            try:
                self.server.stop()
            finally:
                persist.allowed = lambda: False
                lease["released"] = self.id

    @modal.exit()
    def down(self):
        self.finish()

    @modal.asgi_app(label="clipper")
    def web(self):
        return self.server.app


@app.function(schedule=modal.Period(minutes=15))
def keep_awake():
    """Opens the dashboard now and then, so the container is started again if it was ever lost."""
    import urllib.request
    print(urllib.request.urlopen(Clipper().web.get_web_url() + "/healthz", timeout=120).status)
