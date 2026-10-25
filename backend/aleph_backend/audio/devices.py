def input_devices():
    import sounddevice as sd
    return [dict(id=i, name=d['name'], channels=d['max_input_channels'], sample_rate=d['default_samplerate'])
            for i,d in enumerate(sd.query_devices()) if d['max_input_channels'] > 0]
