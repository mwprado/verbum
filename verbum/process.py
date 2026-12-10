"""Managed converter subprocesses, with stderr drained by the OS."""
import base64
import json
import subprocess
import tempfile

class ConverterProcess:
    def __init__(self, args, *, requests=False):
        self.errors = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE if requests else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=self.errors, text=True, encoding="utf-8", bufsize=1)
        except BaseException:
            self.errors.close()
            raise

    def error(self):
        self.errors.seek(0,2)
        size = self.errors.tell()
        self.errors.seek(max(0,size-16384))
        return self.errors.read().strip()

    def close(self):
        p = self.process
        try:
            if p.stdin is not None:
                try:
                    p.stdin.close()
                except OSError:
                    pass
            if p.poll() is None:
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.terminate()
                    try:
                        p.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()
        finally:
            if p.stdout is not None:
                p.stdout.close()
            self.errors.close()

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()

class MediaReaderProcess(ConverterProcess):
    def __init__(self,args):
        super().__init__(args, requests=True)

    def request(self,archive,name):
        p = self.process
        p.stdin.write(json.dumps({"archive":archive,"name":name},separators=(",",":"))+"\n")
        p.stdin.flush()
        line = p.stdout.readline()
        if not line:
            raise ValueError(self.error() or "O leitor de mídia LDOCE5 terminou inesperadamente.")
        return json.loads(line)

    @staticmethod
    def decode(response):
        return base64.b64decode(response["data"],validate=True),response["mime"]
