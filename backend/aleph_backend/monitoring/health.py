def resource_status():
    import psutil
    battery = psutil.sensors_battery()
    memory = psutil.virtual_memory()
    return dict(cpu_percent=psutil.cpu_percent(), memory_percent=memory.percent, available_bytes=memory.available, total_bytes=memory.total,
        battery_percent=battery.percent if battery else None,
        battery_warning=bool(battery and not battery.power_plugged and battery.percent < 20))
