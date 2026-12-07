/*
 * VK_LAYER_TG5050_heapcap - caps the Vulkan memory heap size an application sees.
 *
 * The TG5050 shares 1 GB of RAM between CPU and GPU, and the Mali driver reports the whole
 * 963 MB as one device heap. Azahar's Vulkan renderer sizes a single memory block from that
 * heap (exactly half of it, ~481 MB, committed at start), which together with the rest of the
 * emulator exhausts RAM and gets the game killed. This layer reports a smaller heap
 * (default 256 MB, override with TG5050_VK_HEAP_CAP_MB) so the renderer sizes itself to fit.
 * It also refuses any single allocation above TG5050_VK_ALLOC_CAP_MB (default 200), which makes
 * callers that retry with a smaller size (Azahar's stream buffer) fall back to one that fits.
 *
 * Instance-only layer, no Vulkan headers needed. Build: see build.sh.
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>

#define EXPORT __attribute__((visibility("default")))

typedef int32_t VkResult;
typedef uint64_t VkDeviceSize;
typedef void *VkInstance;
typedef void *VkPhysicalDevice;
typedef void *VkDevice;
typedef void (*PFN_vkVoidFunction)(void);
typedef PFN_vkVoidFunction (*PFN_vkGetInstanceProcAddr)(VkInstance, const char *);
typedef PFN_vkVoidFunction (*PFN_vkGetDeviceProcAddr)(VkDevice, const char *);
typedef PFN_vkVoidFunction (*PFN_vkGetPhysicalDeviceProcAddr)(VkInstance, const char *);

typedef struct { uint32_t sType; const void *pNext; } BaseIn;
typedef struct { uint32_t sType; void *pNext; } BaseOut;

typedef struct { uint32_t propertyFlags; uint32_t heapIndex; } VkMemoryType;
typedef struct { VkDeviceSize size; uint32_t flags; } VkMemoryHeap;
typedef struct {
    uint32_t memoryTypeCount;
    VkMemoryType memoryTypes[32];
    uint32_t memoryHeapCount;
    VkMemoryHeap memoryHeaps[16];
} VkPhysicalDeviceMemoryProperties;
typedef struct { uint32_t sType; void *pNext; VkPhysicalDeviceMemoryProperties memoryProperties; } VkPhysicalDeviceMemoryProperties2;
typedef struct { uint32_t sType; void *pNext; VkDeviceSize heapBudget[16]; VkDeviceSize heapUsage[16]; } VkPhysicalDeviceMemoryBudgetPropertiesEXT;

typedef struct VkLayerInstanceLink_ {
    struct VkLayerInstanceLink_ *pNext;
    PFN_vkGetInstanceProcAddr pfnNextGetInstanceProcAddr;
    PFN_vkGetPhysicalDeviceProcAddr pfnNextGetPhysicalDeviceProcAddr;
} VkLayerInstanceLink;
typedef struct {
    uint32_t sType;
    const void *pNext;
    int32_t function; /* 0 = VK_LAYER_LINK_INFO */
    union { VkLayerInstanceLink *pLayerInfo; void *other; } u;
} VkLayerInstanceCreateInfo;

typedef struct {
    uint32_t sType; /* 1 = LAYER_NEGOTIATE_INTERFACE_STRUCT */
    void *pNext;
    uint32_t loaderLayerInterfaceVersion;
    PFN_vkGetInstanceProcAddr pfnGetInstanceProcAddr;
    PFN_vkGetDeviceProcAddr pfnGetDeviceProcAddr;
    PFN_vkGetPhysicalDeviceProcAddr pfnGetPhysicalDeviceProcAddr;
} VkNegotiateLayerInterface;

typedef struct VkLayerDeviceLink_ {
    struct VkLayerDeviceLink_ *pNext;
    PFN_vkGetInstanceProcAddr pfnNextGetInstanceProcAddr;
    PFN_vkGetDeviceProcAddr pfnNextGetDeviceProcAddr;
} VkLayerDeviceLink;
typedef struct {
    uint32_t sType;
    const void *pNext;
    int32_t function; /* 0 = VK_LAYER_LINK_INFO */
    union { VkLayerDeviceLink *pLayerInfo; void *other; } u;
} VkLayerDeviceCreateInfo;
typedef struct { uint32_t sType; const void *pNext; VkDeviceSize allocationSize; uint32_t memoryTypeIndex; } VkMemoryAllocateInfo;

#define STYPE_LOADER_DEVICE_CREATE_INFO 48
#define STYPE_LOADER_INSTANCE_CREATE_INFO 47
#define STYPE_MEMORY_BUDGET_EXT 1000237000u

typedef VkResult (*PFN_vkCreateInstance)(const void *, const void *, VkInstance *);
typedef void (*PFN_mem1)(VkPhysicalDevice, VkPhysicalDeviceMemoryProperties *);
typedef void (*PFN_mem2)(VkPhysicalDevice, VkPhysicalDeviceMemoryProperties2 *);

static PFN_vkGetInstanceProcAddr g_next_gipa;
static PFN_vkGetDeviceProcAddr g_next_gdpa;
static PFN_mem1 g_real_mem1;
static PFN_mem2 g_real_mem2, g_real_mem2khr;
static VkInstance g_instance;

typedef VkResult (*PFN_vkCreateDevice)(VkPhysicalDevice, const void *, const void *, VkDevice *);
typedef VkResult (*PFN_vkAllocateMemory)(VkDevice, const void *, const void *, void *);
static PFN_vkAllocateMemory g_real_alloc;

static void layer_log(const char *fmt, VkDeviceSize a, VkDeviceSize b)
{
    const char *path = getenv("TG5050_VK_LAYER_LOG");
    if (!path) return;
    FILE *f = fopen(path, "a");
    if (!f) return;
    fprintf(f, fmt, (unsigned long long)a, (unsigned long long)b);
    fclose(f);
}

/* Largest single device-memory allocation allowed (MB). Callers that can fall back to a
 * smaller size (Azahar's stream buffer halves and retries) then get a size that fits. */
static VkDeviceSize alloc_cap_bytes(void)
{
    static VkDeviceSize cached;
    if (!cached) {
        const char *e = getenv("TG5050_VK_ALLOC_CAP_MB");
        long mb = e ? strtol(e, NULL, 10) : 200;
        if (mb < 32) mb = 32;
        cached = (VkDeviceSize)mb * 1024 * 1024;
    }
    return cached;
}

static VkDeviceSize cap_bytes(void)
{
    static VkDeviceSize cached;
    if (!cached) {
        const char *e = getenv("TG5050_VK_HEAP_CAP_MB");
        long mb = e ? strtol(e, NULL, 10) : 256;
        if (mb < 64) mb = 64;
        cached = (VkDeviceSize)mb * 1024 * 1024;
    }
    return cached;
}

static void clamp_props(VkPhysicalDeviceMemoryProperties *p)
{
    VkDeviceSize cap = cap_bytes();
    for (uint32_t i = 0; i < p->memoryHeapCount && i < 16; i++)
        if (p->memoryHeaps[i].size > cap) {
            layer_log("heap clamp %llu -> %llu\n", p->memoryHeaps[i].size, cap);
            p->memoryHeaps[i].size = cap;
        }
}

static void clamp_props2(VkPhysicalDeviceMemoryProperties2 *p)
{
    VkDeviceSize cap = cap_bytes();
    clamp_props(&p->memoryProperties);
    for (BaseOut *n = (BaseOut *)p->pNext; n; n = (BaseOut *)n->pNext) {
        if (n->sType == STYPE_MEMORY_BUDGET_EXT) {
            VkPhysicalDeviceMemoryBudgetPropertiesEXT *b = (VkPhysicalDeviceMemoryBudgetPropertiesEXT *)n;
            for (int i = 0; i < 16; i++) {
                if (b->heapBudget[i] > cap) b->heapBudget[i] = cap;
                if (b->heapUsage[i] > cap) b->heapUsage[i] = cap;
            }
        }
    }
}

static void L_GetMem1(VkPhysicalDevice pd, VkPhysicalDeviceMemoryProperties *p)
{
    g_real_mem1(pd, p);
    clamp_props(p);
}
static void L_GetMem2(VkPhysicalDevice pd, VkPhysicalDeviceMemoryProperties2 *p)
{
    g_real_mem2(pd, p);
    clamp_props2(p);
}
static void L_GetMem2KHR(VkPhysicalDevice pd, VkPhysicalDeviceMemoryProperties2 *p)
{
    g_real_mem2khr(pd, p);
    clamp_props2(p);
}

static VkResult L_CreateInstance(const void *ci, const void *alloc, VkInstance *out)
{
    const VkLayerInstanceCreateInfo *chain = (const VkLayerInstanceCreateInfo *)((const BaseIn *)ci)->pNext;
    while (chain && !(chain->sType == STYPE_LOADER_INSTANCE_CREATE_INFO && chain->function == 0))
        chain = (const VkLayerInstanceCreateInfo *)chain->pNext;
    if (!chain || !chain->u.pLayerInfo) return -3; /* VK_ERROR_INITIALIZATION_FAILED */

    PFN_vkGetInstanceProcAddr next = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    ((VkLayerInstanceCreateInfo *)chain)->u.pLayerInfo = chain->u.pLayerInfo->pNext;

    PFN_vkCreateInstance create = (PFN_vkCreateInstance)next(NULL, "vkCreateInstance");
    if (!create) return -3;
    VkResult r = create(ci, alloc, out);
    if (r != 0) return r;

    g_next_gipa = next;
    g_instance = *out;
    g_real_mem1 = (PFN_mem1)next(*out, "vkGetPhysicalDeviceMemoryProperties");
    g_real_mem2 = (PFN_mem2)next(*out, "vkGetPhysicalDeviceMemoryProperties2");
    g_real_mem2khr = (PFN_mem2)next(*out, "vkGetPhysicalDeviceMemoryProperties2KHR");
    g_next_gdpa = (PFN_vkGetDeviceProcAddr)next(*out, "vkGetDeviceProcAddr");
    return 0;
}

static VkResult L_AllocateMemory(VkDevice dev, const void *info, const void *alloc, void *mem)
{
    VkDeviceSize size = ((const VkMemoryAllocateInfo *)info)->allocationSize;
    if (size > alloc_cap_bytes()) {
        layer_log("alloc %llu refused (cap %llu)\n", size, alloc_cap_bytes());
        return -2; /* VK_ERROR_OUT_OF_DEVICE_MEMORY */
    }
    return g_real_alloc(dev, info, alloc, mem);
}

static VkResult L_CreateDevice(VkPhysicalDevice pd, const void *ci, const void *alloc, VkDevice *out)
{
    const VkLayerDeviceCreateInfo *chain = (const VkLayerDeviceCreateInfo *)((const BaseIn *)ci)->pNext;
    while (chain && !(chain->sType == STYPE_LOADER_DEVICE_CREATE_INFO && chain->function == 0))
        chain = (const VkLayerDeviceCreateInfo *)chain->pNext;
    if (!chain || !chain->u.pLayerInfo) return -3;

    PFN_vkGetInstanceProcAddr next_gipa = chain->u.pLayerInfo->pfnNextGetInstanceProcAddr;
    PFN_vkGetDeviceProcAddr next_gdpa = chain->u.pLayerInfo->pfnNextGetDeviceProcAddr;
    ((VkLayerDeviceCreateInfo *)chain)->u.pLayerInfo = chain->u.pLayerInfo->pNext;

    PFN_vkCreateDevice create = (PFN_vkCreateDevice)next_gipa(g_instance, "vkCreateDevice");
    if (!create) return -3;
    VkResult r = create(pd, ci, alloc, out);
    if (r != 0) return r;

    g_next_gdpa = next_gdpa;
    g_real_alloc = (PFN_vkAllocateMemory)next_gdpa(*out, "vkAllocateMemory");
    layer_log("device created, alloc hook %llu\n", g_real_alloc ? 1 : 0, 0);
    return 0;
}

static PFN_vkVoidFunction L_GetDeviceProcAddr(VkDevice dev, const char *name);

static PFN_vkVoidFunction L_GetInstanceProcAddr(VkInstance inst, const char *name)
{
    if (!strcmp(name, "vkGetInstanceProcAddr")) return (PFN_vkVoidFunction)L_GetInstanceProcAddr;
    if (!strcmp(name, "vkGetDeviceProcAddr")) return (PFN_vkVoidFunction)L_GetDeviceProcAddr;
    if (!strcmp(name, "vkCreateInstance")) return (PFN_vkVoidFunction)L_CreateInstance;
    if (!strcmp(name, "vkCreateDevice")) return (PFN_vkVoidFunction)L_CreateDevice;
    if (g_real_mem1 && !strcmp(name, "vkGetPhysicalDeviceMemoryProperties")) return (PFN_vkVoidFunction)L_GetMem1;
    if (g_real_mem2 && !strcmp(name, "vkGetPhysicalDeviceMemoryProperties2")) return (PFN_vkVoidFunction)L_GetMem2;
    if (g_real_mem2khr && !strcmp(name, "vkGetPhysicalDeviceMemoryProperties2KHR")) return (PFN_vkVoidFunction)L_GetMem2KHR;
    return g_next_gipa ? g_next_gipa(inst, name) : NULL;
}

static PFN_vkVoidFunction L_GetDeviceProcAddr(VkDevice dev, const char *name)
{
    if (!strcmp(name, "vkGetDeviceProcAddr")) return (PFN_vkVoidFunction)L_GetDeviceProcAddr;
    if (g_real_alloc && !strcmp(name, "vkAllocateMemory")) return (PFN_vkVoidFunction)L_AllocateMemory;
    return g_next_gdpa ? g_next_gdpa(dev, name) : NULL;
}

EXPORT VkResult vkNegotiateLoaderLayerInterfaceVersion(VkNegotiateLayerInterface *v)
{
    if (!v || v->sType != 1) return -3;
    if (v->loaderLayerInterfaceVersion > 2) v->loaderLayerInterfaceVersion = 2;
    if (v->loaderLayerInterfaceVersion >= 2) {
        v->pfnGetInstanceProcAddr = L_GetInstanceProcAddr;
        v->pfnGetDeviceProcAddr = L_GetDeviceProcAddr;
        v->pfnGetPhysicalDeviceProcAddr = NULL;
    }
    return 0;
}
