/* Scope: stock keymon only. Games keep access to their virtual input devices. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>
static int virtual_game_input(const char *path) {
 if(!path||strncmp(path,"/dev/input/",11))return 0;
 const char *name=path+11;
 /* keymon handles buttons, never mouse interfaces; avoid its hotplug fd leak. */
 if(!strncmp(name,"mouse",5)||!strcmp(name,"mice"))return 1;
 if(strncmp(name,"event",5)&&strncmp(name,"js",2))return 0;
 char sys[PATH_MAX],resolved[PATH_MAX],device_name[128];
 snprintf(sys,sizeof(sys),"/sys/class/input/%s/device",name);
 if(!realpath(sys,resolved)||!strstr(resolved,"/virtual/input/"))return 0;
 snprintf(sys,sizeof(sys),"/sys/class/input/%s/device/name",name);
 int fd=syscall(SYS_openat,AT_FDCWD,sys,O_RDONLY,0);
 if(fd<0)return 0;
 ssize_t n=read(fd,device_name,sizeof(device_name)-1);close(fd);
 if(n<0)return 0;device_name[n]=0;
 /* The handheld's hardware daemon presents its real controller through uinput. */
 if(!strncmp(device_name,"TRIMUI Player",12))return 0;
 return 1;
}
FILE *fopen(const char *p,const char *m){
 static FILE*(*real)(const char*,const char*);if(!real)real=dlsym(RTLD_NEXT,"fopen");
 if(virtual_game_input(p)){errno=ENODEV;return NULL;}return real(p,m);
}
FILE *fopen64(const char *p,const char *m){
 static FILE*(*real)(const char*,const char*);if(!real)real=dlsym(RTLD_NEXT,"fopen64");
 if(virtual_game_input(p)){errno=ENODEV;return NULL;}return real(p,m);
}
int open(const char*p,int flags,...){
 static int(*real)(const char*,int,...);if(!real)real=dlsym(RTLD_NEXT,"open");
 mode_t mode=0;if(flags&O_CREAT){va_list ap;va_start(ap,flags);mode=va_arg(ap,int);va_end(ap);}
 if(virtual_game_input(p)){errno=ENODEV;return -1;}return real(p,flags,mode);
}
int open64(const char*p,int flags,...){
 static int(*real)(const char*,int,...);if(!real)real=dlsym(RTLD_NEXT,"open64");
 mode_t mode=0;if(flags&O_CREAT){va_list ap;va_start(ap,flags);mode=va_arg(ap,int);va_end(ap);}
 if(virtual_game_input(p)){errno=ENODEV;return -1;}return real(p,flags,mode);
}
