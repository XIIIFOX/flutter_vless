using System.Runtime.InteropServices;

// A real-time SystemTraceProvider session. StartTrace never replaces an existing
// session. Stop by our handle only. Its final stats include real-time buffer loss.
sealed class KernelSession : IDisposable
{
    // EVENT_TRACE_PROPERTIES v1 on x64, followed by space for two 1024 WCHAR names.
    const int Header = 120, Total = Header + 4096;
    [StructLayout(LayoutKind.Sequential, Size = Total)]
    struct Properties
    {
        public uint Size, Provider;
        public ulong History, Timestamp;
        public Guid Id;
        public uint Clock, Flags;
        public uint BufferKB, Minimum, Maximum, FileSize, Mode, FlushTimer, Enabled, Age;
        public uint Buffers, Free, EventsLost, Written, LogBuffersLost, RealTimeBuffersLost;
        public ulong LoggerThread;
        public uint FileOffset, NameOffset;
    }

    [DllImport("advapi32.dll", ExactSpelling = true, CharSet = CharSet.Unicode)]
    static extern uint StartTraceW(out ulong handle, string name, ref Properties properties);
    [DllImport("advapi32.dll", ExactSpelling = true)]
    static extern uint ControlTraceW(ulong handle, IntPtr name, ref Properties properties, uint code);

    [DllImport("kernel32.dll", ExactSpelling = true)]
    static extern uint GetActiveProcessorCount(ushort group);
    public static int ProcessorCount => checked((int)GetActiveProcessorCount(0xffff));

    public static bool LayoutValid => Marshal.SizeOf<Properties>() == Total &&
        Marshal.OffsetOf<Properties>(nameof(Properties.NameOffset)).ToInt32() == Header - sizeof(uint);

    readonly Guid id = Guid.NewGuid();
    ulong handle;
    public string Name => "FlutterVlessScheduler-" + id.ToString("N");
    public uint Lost { get; private set; }
    public uint BuffersLost { get; private set; }

    Properties NewProperties() => new()
    {
        Size = Total, Id = id, Flags = 0x20000, NameOffset = Header // WNODE_FLAG_TRACED_GUID
    };

    public KernelSession()
    {
        if (!OperatingSystem.IsWindows() || RuntimeInformation.ProcessArchitecture != Architecture.X64 || !LayoutValid)
            throw new PlatformNotSupportedException();
        var props = NewProperties();
        props.Clock = 1; // QPC
        props.Mode = 0x02000000 | 0x100; // SYSTEM_LOGGER_MODE | REAL_TIME_MODE
        props.Enabled = 1 | 2 | 0x10; // PROCESS | THREAD | CSWITCH
        props.BufferKB = 64;
        props.FlushTimer = 1;
        uint error = StartTraceW(out handle, Name, ref props);
        if (error != 0) Marshal.ThrowExceptionForHR(unchecked((int)(0x80070000 | error)));
    }

    void Control(uint operation)
    {
        var props = NewProperties();
        props.FileOffset = Header + 2048;
        uint error = ControlTraceW(handle, IntPtr.Zero, ref props, operation);
        if (error != 0) Marshal.ThrowExceptionForHR(unchecked((int)(0x80070000 | error)));
        Lost = Math.Max(Lost, props.EventsLost);
        BuffersLost = Math.Max(BuffersLost, Math.Max(props.RealTimeBuffersLost, props.LogBuffersLost));
    }

    public void Flush() => Control(3);
    public void Dispose()
    {
        if (handle == 0) return;
        Control(1);
        handle = 0;
    }
}
