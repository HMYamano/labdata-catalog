/* Mac版の入口（決定022）。アプリの中のPythonを、このプログラムの中で動かす。

   別のプログラムを起動しないので、外付けHDDを読む許可や、Dockの名前とアイコンが、このアプリのものになる。
   - そのまま開くと、app/desktop.py を動かす。
   - 引数を付けると、ふつうのPythonとして動く（共有用のサーバーの起動と、動作の確認に使う）。
   データは、アプリとは別の ~/Library/Application Support/labdata に置く。 */

#include <dlfcn.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    char raw[PATH_MAX], self[PATH_MAX], root[PATH_MAX], path[PATH_MAX + 64];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, self)) return 1;
    strcpy(root, self);
    for (int i = 0; i < 2; i++) { /* Contents/MacOS/labdata から Contents へ */
        char *slash = strrchr(root, '/');
        if (!slash) return 1;
        *slash = 0;
    }

    /* このパソコンに別のPythonの設定があっても、影響を受けない */
    unsetenv("PYTHONPATH");
    unsetenv("PYTHONSTARTUP");
    snprintf(path, sizeof path, "%s/Resources/python", root);
    setenv("PYTHONHOME", path, 1);
    const char *home = getenv("HOME");
    if (home) {
        snprintf(path, sizeof path, "%s/Library/Application Support/labdata", home);
        setenv("LABDATA_DATA_DIR", path, 0);
    }

    snprintf(path, sizeof path, "%s/Resources/python/lib/libpython" PYTHON_VERSION ".dylib", root);
    void *library = dlopen(path, RTLD_NOW | RTLD_GLOBAL);
    int (*run)(int, char **) = library ? (int (*)(int, char **))dlsym(library, "Py_BytesMain") : NULL;
    if (!run) {
        fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    argv[0] = self; /* sys.executable が、このプログラムになる */
    if (argc > 1) return run(argc, argv);
    snprintf(path, sizeof path, "%s/Resources/app/desktop.py", root);
    char *args[] = {self, "-s", "-B", path, NULL};
    return run(4, args);
}
