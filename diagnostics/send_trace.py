"""Diagnostic observation only; never used by the production worker."""
import time
import telethon


class SendTrace:
    def __init__(self, client, request):
        self.sender = getattr(client, '_sender', None)
        self.request = request
        self.original = None
        self.wrapper = None
        self.enter_ns = self.queued_ns = self.response_ns = None
        self.response_error = None
        self.calls = 0

    def install(self):
        # Private API inspected against the project's pinned version. Other versions
        # still run the experiment, with these fields explicitly unavailable.
        if telethon.__version__ != '1.45.0' or not callable(getattr(self.sender, 'send', None)):
            return False
        self.original = self.sender.send
        def observe(request, *args, **kwargs):
            if request is not self.request:
                return self.original(request, *args, **kwargs)
            self.calls += 1
            if self.calls != 1:
                return self.original(request, *args, **kwargs)
            self.enter_ns = time.perf_counter_ns()
            future = self.original(request, *args, **kwargs)
            self.queued_ns = time.perf_counter_ns()
            def ready(done):
                self.response_ns = time.perf_counter_ns()
                if done.cancelled():
                    self.response_error = 'CancelledError'
                else:
                    error = done.exception()
                    self.response_error = type(error).__name__ if error else None
            future.add_done_callback(ready)
            return future
        self.wrapper = observe
        self.sender.send = observe
        return True

    def restore(self):
        if self.original is not None and self.sender.send is self.wrapper:
            self.sender.send = self.original

    def metrics(self, dispatch_ns):
        def elapsed(a,b): return (b-a)/1e6 if a is not None and b is not None else None
        return dict(enqueue_trace_available=self.original is not None,
            enqueue_calls=self.calls,
            dispatch_to_enqueue_ms=elapsed(dispatch_ns,self.enter_ns),
            serialization_and_enqueue_ms=elapsed(self.enter_ns,self.queued_ns),
            enqueue_to_response_ms=elapsed(self.queued_ns,self.response_ns),
            sender_response_error=self.response_error)
