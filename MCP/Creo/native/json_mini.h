#ifndef CAD_AGENT_HUB_JSON_MINI_H
#define CAD_AGENT_HUB_JSON_MINI_H

#include <stddef.h>
#include <wchar.h>

typedef enum {
    J_NULL = 0,
    J_BOOL,
    J_NUMBER,
    J_STRING,
    J_ARRAY,
    J_OBJECT
} jtype_t;

typedef struct jval jval_t;

typedef struct {
    char *key;
    jval_t *value;
} jpair_t;

struct jval {
    jtype_t type;
    union {
        int boolean;
        double number;
        char *string;
        struct {
            jval_t **items;
            size_t count;
            size_t cap;
        } array;
        struct {
            jpair_t *pairs;
            size_t count;
            size_t cap;
        } object;
    } u;
};

/* Parse UTF-8 JSON text into a jval_t tree. Returns NULL on syntax error. */
jval_t *jval_parse(const char *text, size_t length);
void jval_free(jval_t *val);

/* Object / array accessors */
const jval_t *jobj_get(const jval_t *obj, const char *key);
int jval_as_string(const jval_t *val, const char **out);
int jval_as_double(const jval_t *val, double *out);
int jval_as_int(const jval_t *val, int *out);
int jval_as_bool(const jval_t *val, int *out);
int jobj_get_string(const jval_t *obj, const char *key, const char **out);
int jobj_get_double(const jval_t *obj, const char *key, double *out);
int jobj_get_int(const jval_t *obj, const char *key, int *out);
int jobj_get_bool(const jval_t *obj, const char *key, int *out);

/* Read all bytes from stdin (up to max_bytes). Caller frees returned buffer. */
char *read_stdin_utf8(size_t max_bytes, size_t *out_len);

/* Dynamic UTF-8 JSON string builder */
typedef struct {
    char *data;
    size_t len;
    size_t cap;
    int oom;
} jbuf_t;

void jb_init(jbuf_t *b);
void jb_free(jbuf_t *b);
void jb_raw(jbuf_t *b, const char *s);
void jb_char(jbuf_t *b, char c);
void jb_str(jbuf_t *b, const char *utf8);
void jb_wstr(jbuf_t *b, const wchar_t *wide);
void jb_key(jbuf_t *b, const char *key, int *first);
void jb_int(jbuf_t *b, long long v);
void jb_uint(jbuf_t *b, unsigned long long v);
void jb_double(jbuf_t *b, double v);
void jb_bool(jbuf_t *b, int v);
void jb_vec3(jbuf_t *b, const double v[3]);

#endif
