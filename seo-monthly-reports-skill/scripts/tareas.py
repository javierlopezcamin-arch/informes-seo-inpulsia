#!/usr/bin/env python3
"""
Extracciones en segundo plano: se lanzan todas al empezar y se recogen cuando hacen falta.

Lo que imprime cada una se guarda y sale al recogerla, así el registro (y el panel, que lo lee) sigue
el mismo orden que si fueran de una en una.
"""

import io
import sys
import threading

_LOCAL = threading.local()


class _Salida:
    """Sustituye a stdout: lo que escribe un hilo con tarea va a su memoria; el resto, a la pantalla."""

    def __init__(self, real):
        self._real = real

    def write(self, text):
        return (getattr(_LOCAL, "buffer", None) or self._real).write(text)

    def flush(self):
        self._real.flush()

    def __getattr__(self, name):
        return getattr(self._real, name)


class Tareas:
    def __init__(self):
        self._jobs = {}
        if not isinstance(sys.stdout, _Salida):
            sys.stdout = _Salida(sys.stdout)

    def lanzar(self, nombre, fn, *args, **kwargs):
        job = {"buffer": io.StringIO(), "valor": None, "error": None}

        def _run():
            _LOCAL.buffer = job["buffer"]
            try:
                job["valor"] = fn(*args, **kwargs)
            except Exception as e:
                job["error"] = e

        # daemon: si el informe se cancela, no hay que esperar a lo que quede en marcha
        job["hilo"] = threading.Thread(target=_run, daemon=True)
        self._jobs[nombre] = job
        job["hilo"].start()

    def __contains__(self, nombre):
        return nombre in self._jobs

    def recoger(self, nombre):
        """Espera a la tarea, saca lo que imprimió y devuelve su resultado (o lanza su error)."""
        job = self._jobs[nombre]
        job["hilo"].join()
        text = job["buffer"].getvalue()
        if text:
            print(text, end="", flush=True)
            job["buffer"] = io.StringIO()
        if job["error"]:
            raise job["error"]
        return job["valor"]
