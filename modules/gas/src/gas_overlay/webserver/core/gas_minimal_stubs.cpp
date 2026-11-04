#include <stdint.h>
#include <stddef.h>

char md5[] = "gas-minimal-build";

void dnp3StartServer(int port)
{
    // DNP3 is disabled in the minimal gas PLC build.
}

int processEnipMessage(unsigned char *buffer, int buffer_size)
{
    // ENIP is disabled in the minimal gas PLC build.
    return 0;
}

void initializeMB()
{
    // Modbus master is disabled in the minimal gas PLC build.
}

void updateBuffersIn_MB()
{
    // Modbus master is disabled in the minimal gas PLC build.
}

void updateBuffersOut_MB()
{
    // Modbus master is disabled in the minimal gas PLC build.
}

uint16_t get_var_count(void)
{
    return 0;
}

size_t get_var_size(size_t idx)
{
    return 0;
}

void *get_var_addr(size_t idx)
{
    return 0;
}

void set_trace(size_t idx, bool forced, void *val)
{
    // Debug trace is disabled in the minimal gas PLC build.
}

void set_endianness(uint8_t value)
{
    // Debug endianness handling is disabled in the minimal gas PLC build.
}
