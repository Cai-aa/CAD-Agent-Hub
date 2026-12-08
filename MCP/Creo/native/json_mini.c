#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <io.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "json_mini.h"

#define JSON_MAX_DEPTH 64

typedef struct {
    const char *src;
    size_t len;
    size_t pos;
    int depth;
} parser_t;

static void skip_ws(parser_t *p)
{
    while (p->pos < p->len) {
        unsigned char c = (unsigned char)p->src[p->pos];
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n')
            ++p->pos;
        else
            break;
    }
}

static jval_t *jval_new(jtype_t type)
{
    jval_t *v = (jval_t *)calloc(1, sizeof(jval_t));
    if (v)
        v->type = type;
    return v;
}

void jval_free(jval_t *val)
{
    if (!val)
        return;
    switch (val->type) {
    case J_STRING:
        free(val->u.string);
        break;
    case J_ARRAY:
        for (size_t i = 0; i < val->u.array.count; ++i)
            jval_free(val->u.array.items[i]);
        free(val->u.array.items);
        break;
    case J_OBJECT:
        for (size_t i = 0; i < val->u.object.count; ++i) {
            free(val->u.object.pairs[i].key);
            jval_free(val->u.object.pairs[i].value);
        }
        free(val->u.object.pairs);
        break;
    default:
        break;
    }
    free(val);
}

static int hex_val(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

static int parse_hex4(parser_t *p, unsigned int *out)
{
    if (p->pos + 4 > p->len)
        return 0;
    unsigned int val = 0;
    for (int i = 0; i < 4; ++i) {
        int h = hex_val(p->src[p->pos + i]);
        if (h < 0)
            return 0;
        val = (val << 4) | (unsigned int)h;
    }
    p->pos += 4;
    *out = val;
    return 1;
}

static int append_byte(char **buf, size_t *len, size_t *cap, char c)
{
    if (*len + 2 > *cap) {
        size_t ncap = (*cap == 0) ? 64 : (*cap * 2);
        char *nbuf = (char *)realloc(*buf, ncap);
        if (!nbuf)
            return 0;
        *buf = nbuf;
        *cap = ncap;
    }
    (*buf)[(*len)++] = c;
    (*buf)[*len] = '\0';
    return 1;
}

static int append_utf8(char **buf, size_t *len, size_t *cap, unsigned int cp)
{
    if (cp <= 0x7F) {
        return append_byte(buf, len, cap, (char)cp);
    } else if (cp <= 0x7FF) {
        return append_byte(buf, len, cap, (char)(0xC0 | (cp >> 6))) &&
               append_byte(buf, len, cap, (char)(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        return append_byte(buf, len, cap, (char)(0xE0 | (cp >> 12))) &&
               append_byte(buf, len, cap, (char)(0x80 | ((cp >> 6) & 0x3F))) &&
               append_byte(buf, len, cap, (char)(0x80 | (cp & 0x3F)));
    } else if (cp <= 0x10FFFF) {
        return append_byte(buf, len, cap, (char)(0xF0 | (cp >> 18))) &&
               append_byte(buf, len, cap, (char)(0x80 | ((cp >> 12) & 0x3F))) &&
               append_byte(buf, len, cap, (char)(0x80 | ((cp >> 6) & 0x3F))) &&
               append_byte(buf, len, cap, (char)(0x80 | (cp & 0x3F)));
    }
    return 0;
}

static char *parse_string_raw(parser_t *p)
{
    if (p->pos >= p->len || p->src[p->pos] != '"')
        return NULL;
    ++p->pos;
    char *buf = (char *)malloc(32);
    if (!buf)
        return NULL;
    buf[0] = '\0';
    size_t len = 0, cap = 32;

    while (p->pos < p->len) {
        unsigned char c = (unsigned char)p->src[p->pos++];
        if (c == '"')
            return buf;
        if (c < 0x20) {
            free(buf);
            return NULL;
        }
        if (c == '\\') {
            if (p->pos >= p->len) {
                free(buf);
                return NULL;
            }
            char esc = p->src[p->pos++];
            switch (esc) {
            case '"':  if (!append_byte(&buf, &len, &cap, '"'))  goto fail; break;
            case '\\': if (!append_byte(&buf, &len, &cap, '\\')) goto fail; break;
            case '/':  if (!append_byte(&buf, &len, &cap, '/'))  goto fail; break;
            case 'b':  if (!append_byte(&buf, &len, &cap, '\b')) goto fail; break;
            case 'f':  if (!append_byte(&buf, &len, &cap, '\f')) goto fail; break;
            case 'n':  if (!append_byte(&buf, &len, &cap, '\n')) goto fail; break;
            case 'r':  if (!append_byte(&buf, &len, &cap, '\r')) goto fail; break;
            case 't':  if (!append_byte(&buf, &len, &cap, '\t')) goto fail; break;
            case 'u': {
                unsigned int u1 = 0;
                if (!parse_hex4(p, &u1))
                    goto fail;
                if (u1 >= 0xD800 && u1 <= 0xDBFF) {
                    if (p->pos + 2 > p->len || p->src[p->pos] != '\\' || p->src[p->pos + 1] != 'u')
                        goto fail;
                    p->pos += 2;
                    unsigned int u2 = 0;
                    if (!parse_hex4(p, &u2) || u2 < 0xDC00 || u2 > 0xDFFF)
                        goto fail;
                    u1 = 0x10000 + (((u1 - 0xD800) << 10) | (u2 - 0xDC00));
                } else if (u1 >= 0xDC00 && u1 <= 0xDFFF) {
                    goto fail;
                }
                if (!append_utf8(&buf, &len, &cap, u1))
                    goto fail;
                break;
            }
            default:
                goto fail;
            }
        } else {
            if (!append_byte(&buf, &len, &cap, (char)c))
                goto fail;
        }
    }
fail:
    free(buf);
    return NULL;
}

static jval_t *parse_value(parser_t *p);

static jval_t *parse_array(parser_t *p)
{
    ++p->pos; /* skip '[' */
    skip_ws(p);
    jval_t *arr = jval_new(J_ARRAY);
    if (!arr)
        return NULL;
    if (p->pos < p->len && p->src[p->pos] == ']') {
        ++p->pos;
        return arr;
    }
    for (;;) {
        skip_ws(p);
        jval_t *item = parse_value(p);
        if (!item) {
            jval_free(arr);
            return NULL;
        }
        if (arr->u.array.count == arr->u.array.cap) {
            size_t ncap = arr->u.array.cap ? arr->u.array.cap * 2 : 8;
            jval_t **nitems = (jval_t **)realloc(arr->u.array.items, ncap * sizeof(jval_t *));
            if (!nitems) {
                jval_free(item);
                jval_free(arr);
                return NULL;
            }
            arr->u.array.items = nitems;
            arr->u.array.cap = ncap;
        }
        arr->u.array.items[arr->u.array.count++] = item;
        skip_ws(p);
        if (p->pos < p->len && p->src[p->pos] == ',') {
            ++p->pos;
            continue;
        }
        if (p->pos < p->len && p->src[p->pos] == ']') {
            ++p->pos;
            return arr;
        }
        jval_free(arr);
        return NULL;
    }
}

static jval_t *parse_object(parser_t *p)
{
    ++p->pos; /* skip '{' */
    skip_ws(p);
    jval_t *obj = jval_new(J_OBJECT);
    if (!obj)
        return NULL;
    if (p->pos < p->len && p->src[p->pos] == '}') {
        ++p->pos;
        return obj;
    }
    for (;;) {
        skip_ws(p);
        char *key = parse_string_raw(p);
        if (!key) {
            jval_free(obj);
            return NULL;
        }
        skip_ws(p);
        if (p->pos >= p->len || p->src[p->pos] != ':') {
            free(key);
            jval_free(obj);
            return NULL;
        }
        ++p->pos;
        skip_ws(p);
        jval_t *val = parse_value(p);
        if (!val) {
            free(key);
            jval_free(obj);
            return NULL;
        }
        if (obj->u.object.count == obj->u.object.cap) {
            size_t ncap = obj->u.object.cap ? obj->u.object.cap * 2 : 8;
            jpair_t *npairs = (jpair_t *)realloc(obj->u.object.pairs, ncap * sizeof(jpair_t));
            if (!npairs) {
                free(key);
                jval_free(val);
                jval_free(obj);
                return NULL;
            }
            obj->u.object.pairs = npairs;
            obj->u.object.cap = ncap;
        }
        obj->u.object.pairs[obj->u.object.count].key = key;
        obj->u.object.pairs[obj->u.object.count].value = val;
        ++obj->u.object.count;
        skip_ws(p);
        if (p->pos < p->len && p->src[p->pos] == ',') {
            ++p->pos;
            continue;
        }
        if (p->pos < p->len && p->src[p->pos] == '}') {
            ++p->pos;
            return obj;
        }
        jval_free(obj);
        return NULL;
    }
}

static jval_t *parse_number(parser_t *p)
{
    size_t start = p->pos;
    if (p->pos < p->len && p->src[p->pos] == '-')
        ++p->pos;
    if (p->pos >= p->len)
        return NULL;
    if (p->src[p->pos] == '0') {
        ++p->pos;
    } else if (p->src[p->pos] >= '1' && p->src[p->pos] <= '9') {
        while (p->pos < p->len && p->src[p->pos] >= '0' && p->src[p->pos] <= '9')
            ++p->pos;
    } else {
        return NULL;
    }
    if (p->pos < p->len && p->src[p->pos] == '.') {
        ++p->pos;
        if (p->pos >= p->len || p->src[p->pos] < '0' || p->src[p->pos] > '9')
            return NULL;
        while (p->pos < p->len && p->src[p->pos] >= '0' && p->src[p->pos] <= '9')
            ++p->pos;
    }
    if (p->pos < p->len && (p->src[p->pos] == 'e' || p->src[p->pos] == 'E')) {
        ++p->pos;
        if (p->pos < p->len && (p->src[p->pos] == '+' || p->src[p->pos] == '-'))
            ++p->pos;
        if (p->pos >= p->len || p->src[p->pos] < '0' || p->src[p->pos] > '9')
            return NULL;
        while (p->pos < p->len && p->src[p->pos] >= '0' && p->src[p->pos] <= '9')
            ++p->pos;
    }
    size_t nlen = p->pos - start;
    if (nlen == 0 || nlen > 128)
        return NULL;
    char tmp[132];
    memcpy(tmp, p->src + start, nlen);
    tmp[nlen] = '\0';
    errno = 0;
    char *end = NULL;
    double value = strtod(tmp, &end);
    if (errno == ERANGE || end != tmp + nlen || !isfinite(value))
        return NULL;
    jval_t *v = jval_new(J_NUMBER);
    if (v)
        v->u.number = value;
    return v;
}

static jval_t *parse_value(parser_t *p)
{
    skip_ws(p);
    if (p->pos >= p->len || p->depth >= JSON_MAX_DEPTH)
        return NULL;
    char c = p->src[p->pos];
    if (c == '{') {
        ++p->depth;
        jval_t *v = parse_object(p);
        --p->depth;
        return v;
    }
    if (c == '[') {
        ++p->depth;
        jval_t *v = parse_array(p);
        --p->depth;
        return v;
    }
    if (c == '"') {
        char *s = parse_string_raw(p);
        if (!s)
            return NULL;
        jval_t *v = jval_new(J_STRING);
        if (!v) {
            free(s);
            return NULL;
        }
        v->u.string = s;
        return v;
    }
    if (c == '-' || (c >= '0' && c <= '9'))
        return parse_number(p);
    if (p->pos + 4 <= p->len && memcmp(p->src + p->pos, "true", 4) == 0) {
        p->pos += 4;
        jval_t *v = jval_new(J_BOOL);
        if (v) v->u.boolean = 1;
        return v;
    }
    if (p->pos + 5 <= p->len && memcmp(p->src + p->pos, "false", 5) == 0) {
        p->pos += 5;
        jval_t *v = jval_new(J_BOOL);
        if (v) v->u.boolean = 0;
        return v;
    }
    if (p->pos + 4 <= p->len && memcmp(p->src + p->pos, "null", 4) == 0) {
        p->pos += 4;
        return jval_new(J_NULL);
    }
    return NULL;
}

jval_t *jval_parse(const char *text, size_t length)
{
    if (!text)
        return NULL;
    /* Strip optional UTF-8 BOM */
    if (length >= 3 && (unsigned char)text[0] == 0xEF &&
        (unsigned char)text[1] == 0xBB && (unsigned char)text[2] == 0xBF) {
        text += 3;
        length -= 3;
    }
    parser_t p = {text, length, 0, 0};
    jval_t *root = parse_value(&p);
    if (!root)
        return NULL;
    skip_ws(&p);
    if (p.pos != p.len) {
        jval_free(root);
        return NULL;
    }
    return root;
}

const jval_t *jobj_get(const jval_t *obj, const char *key)
{
    if (!obj || obj->type != J_OBJECT || !key)
        return NULL;
    for (size_t i = 0; i < obj->u.object.count; ++i) {
        if (strcmp(obj->u.object.pairs[i].key, key) == 0)
            return obj->u.object.pairs[i].value;
    }
    return NULL;
}

int jval_as_string(const jval_t *val, const char **out)
{
    if (!val || val->type != J_STRING || !out)
        return 0;
    *out = val->u.string;
    return 1;
}

int jval_as_double(const jval_t *val, double *out)
{
    if (!val || val->type != J_NUMBER || !out || !isfinite(val->u.number))
        return 0;
    *out = val->u.number;
    return 1;
}

int jval_as_int(const jval_t *val, int *out)
{
    double d = 0.0;
    if (!jval_as_double(val, &d))
        return 0;
    if (d < (double)INT_MIN || d > (double)INT_MAX || floor(d) != d)
        return 0;
    *out = (int)d;
    return 1;
}

int jval_as_bool(const jval_t *val, int *out)
{
    if (!val || val->type != J_BOOL || !out)
        return 0;
    *out = val->u.boolean;
    return 1;
}

int jobj_get_string(const jval_t *obj, const char *key, const char **out)
{
    return jval_as_string(jobj_get(obj, key), out);
}

int jobj_get_double(const jval_t *obj, const char *key, double *out)
{
    return jval_as_double(jobj_get(obj, key), out);
}

int jobj_get_int(const jval_t *obj, const char *key, int *out)
{
    return jval_as_int(jobj_get(obj, key), out);
}

int jobj_get_bool(const jval_t *obj, const char *key, int *out)
{
    return jval_as_bool(jobj_get(obj, key), out);
}

char *read_stdin_utf8(size_t max_bytes, size_t *out_len)
{
    _setmode(_fileno(stdin), _O_BINARY);
    size_t cap = 4096;
    size_t len = 0;
    char *buf = (char *)malloc(cap);
    if (!buf)
        return NULL;
    for (;;) {
        if (len + 4096 + 1 > cap) {
            size_t ncap = cap * 2;
            if (ncap > max_bytes + 1)
                ncap = max_bytes + 1;
            if (ncap <= cap) {
                free(buf);
                return NULL;
            }
            char *nbuf = (char *)realloc(buf, ncap);
            if (!nbuf) {
                free(buf);
                return NULL;
            }
            buf = nbuf;
            cap = ncap;
        }
        size_t space = cap - len - 1;
        if (space > 4096)
            space = 4096;
        size_t got = fread(buf + len, 1, space, stdin);
        len += got;
        if (got < space) {
            if (ferror(stdin)) {
                free(buf);
                return NULL;
            }
            break;
        }
        if (len >= max_bytes) {
            free(buf);
            return NULL;
        }
    }
    buf[len] = '\0';
    if (out_len)
        *out_len = len;
    return buf;
}

static void jb_ensure(jbuf_t *b, size_t extra)
{
    if (b->oom)
        return;
    if (b->len + extra + 1 <= b->cap)
        return;
    size_t ncap = b->cap ? b->cap * 2 : 512;
    while (ncap < b->len + extra + 1)
        ncap *= 2;
    char *ndata = (char *)realloc(b->data, ncap);
    if (!ndata) {
        b->oom = 1;
        return;
    }
    b->data = ndata;
    b->cap = ncap;
}

void jb_init(jbuf_t *b)
{
    b->data = NULL;
    b->len = 0;
    b->cap = 0;
    b->oom = 0;
    jb_ensure(b, 512);
    if (b->data)
        b->data[0] = '\0';
}

void jb_free(jbuf_t *b)
{
    free(b->data);
    b->data = NULL;
    b->len = 0;
    b->cap = 0;
}

void jb_char(jbuf_t *b, char c)
{
    jb_ensure(b, 1);
    if (b->oom) return;
    b->data[b->len++] = c;
    b->data[b->len] = '\0';
}

void jb_raw(jbuf_t *b, const char *s)
{
    if (!s) return;
    size_t n = strlen(s);
    jb_ensure(b, n);
    if (b->oom) return;
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}

void jb_str(jbuf_t *b, const char *utf8)
{
    jb_char(b, '"');
    if (utf8) {
        for (const unsigned char *p = (const unsigned char *)utf8; *p; ++p) {
            if (*p == '"' || *p == '\\') {
                jb_char(b, '\\');
                jb_char(b, (char)*p);
            } else if (*p == '\n') {
                jb_raw(b, "\\n");
            } else if (*p == '\r') {
                jb_raw(b, "\\r");
            } else if (*p == '\t') {
                jb_raw(b, "\\t");
            } else if (*p < 0x20) {
                char esc[8];
                snprintf(esc, sizeof(esc), "\\u%04x", (unsigned int)*p);
                jb_raw(b, esc);
            } else {
                jb_char(b, (char)*p);
            }
        }
    }
    jb_char(b, '"');
}

void jb_wstr(jbuf_t *b, const wchar_t *wide)
{
    if (!wide || !*wide) {
        jb_raw(b, "\"\"");
        return;
    }
    int needed = WideCharToMultiByte(CP_UTF8, 0, wide, -1, NULL, 0, NULL, NULL);
    if (needed <= 0) {
        jb_raw(b, "\"\"");
        return;
    }
    char stack_buf[512];
    char *utf8 = (needed <= (int)sizeof(stack_buf)) ? stack_buf : (char *)malloc((size_t)needed);
    if (!utf8) {
        b->oom = 1;
        return;
    }
    WideCharToMultiByte(CP_UTF8, 0, wide, -1, utf8, needed, NULL, NULL);
    jb_str(b, utf8);
    if (utf8 != stack_buf)
        free(utf8);
}

void jb_key(jbuf_t *b, const char *key, int *first)
{
    if (first && !*first)
        jb_char(b, ',');
    if (first)
        *first = 0;
    jb_str(b, key);
    jb_char(b, ':');
}

void jb_int(jbuf_t *b, long long v)
{
    char tmp[32];
    snprintf(tmp, sizeof(tmp), "%lld", v);
    jb_raw(b, tmp);
}

void jb_uint(jbuf_t *b, unsigned long long v)
{
    char tmp[32];
    snprintf(tmp, sizeof(tmp), "%llu", v);
    jb_raw(b, tmp);
}

void jb_double(jbuf_t *b, double v)
{
    if (!isfinite(v)) {
        jb_raw(b, "null");
        return;
    }
    if (fabs(v) < 1e-12)
        v = 0.0;
    char tmp[64];
    snprintf(tmp, sizeof(tmp), "%.12g", v);
    jb_raw(b, tmp);
}

void jb_bool(jbuf_t *b, int v)
{
    jb_raw(b, v ? "true" : "false");
}

void jb_vec3(jbuf_t *b, const double v[3])
{
    jb_char(b, '[');
    jb_double(b, v[0]);
    jb_char(b, ',');
    jb_double(b, v[1]);
    jb_char(b, ',');
    jb_double(b, v[2]);
    jb_char(b, ']');
}
