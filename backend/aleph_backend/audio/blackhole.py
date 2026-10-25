from .devices import input_devices

def blackhole_devices():
    return [d for d in input_devices() if "blackhole" in d['name'].lower()]
