#ifndef CAD_AGENT_HUB_GEOMETRY_H
#define CAD_AGENT_HUB_GEOMETRY_H

#include <ProToolkit.h>

int geometry_command(const wchar_t *command);
void run_geometry(int argc, wchar_t **argv);
int valid_name(const wchar_t *text, size_t maximum);
void fail(const char *stage, ProError status, int changed);

#endif
