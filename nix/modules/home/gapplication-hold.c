/* Preloaded into a GApplication started with --gapplication-service, holds the application
 * before running it, so the service stays resident once its last window closes and the next
 * window opens without the application starting again. Built without libc: its few symbols
 * bind to the host's glibc and GIO at runtime. It drops LD_PRELOAD so child processes (the
 * terminal's shells) never inherit it. */
#define _GNU_SOURCE
#include <dlfcn.h>

typedef struct _GApplication GApplication;
void g_application_hold(GApplication *application);
int unsetenv(const char *name);

static int same(const char *a, const char *b) {
  while (*a && *a == *b) a++, b++;
  return *a == *b;
}

int g_application_run(GApplication *application, int argc, char **argv) {
  int (*run)(GApplication *, int, char **) =
      (int (*)(GApplication *, int, char **))dlsym(RTLD_NEXT, "g_application_run");
  unsetenv("LD_PRELOAD");
  for (int i = 1; i < argc; i++)
    if (same(argv[i], "--gapplication-service")) {
      g_application_hold(application);
      break;
    }
  return run(application, argc, argv);
}
