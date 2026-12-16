#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#include <Pro2dEntdef.h>
#include <ProArray.h>
#include <ProAsmcomp.h>
#include <ProAsmcomppath.h>
#include <ProAxis.h>
#include <ProBodyOpts.h>
#include <ProChamfer.h>
#include <ProCollect.h>
#include <ProContour.h>
#include <ProCrvcollection.h>
#include <ProCsys.h>
#include <ProCsysdata.h>
#include <ProCurvedata.h>
#include <ProDirection.h>
#include <ProDtmCrv.h>
#include <ProDtmPln.h>
#include <ProEdge.h>
#include <ProElemId.h>
#include <ProElement.h>
#include <ProElempath.h>
#include <ProExtrude.h>
#include <ProFeatForm.h>
#include <ProFeatIntr.h>
#include <ProFeatType.h>
#include <ProFeature.h>
#include <ProGeomitem.h>
#include <ProGeomitemdata.h>
#include <ProHole.h>
#include <ProItemerr.h>
#include <ProMdl.h>
#include <ProMdlUnits.h>
#include <ProModelitem.h>
#include <ProParameter.h>
#include <ProPattern.h>
#include <ProReference.h>
#include <ProRevolve.h>
#include <ProRound.h>
#include <ProSecdim.h>
#include <ProSecerror.h>
#include <ProSection.h>
#include <ProSelection.h>
#include <ProSolid.h>
#include <ProSolidBody.h>
#include <ProStdSection.h>
#include <ProSurface.h>
#include <ProSurfacedata.h>
#include <ProSweep.h>
#include <ProWindows.h>

#include "geometry.h"
#include "json_mini.h"
#include "modeling.h"

#define MAX_STDIN_JSON_BYTES (4 * 1024 * 1024)
#define MAX_POLY_POINTS 1024
#define MAX_ROUND_EDGES 512

int modeling_json_command(int argc, wchar_t **argv)
{
    return argc == 2 && (wcscmp(argv[1], L"json") == 0 || wcscmp(argv[1], L"--json") == 0);
}

/* ========================================================================= */
/*                         UTF-8 / Wide Helpers                              */
/* ========================================================================= */

static int utf8_to_wide(const char *utf8, wchar_t *dst, size_t dst_cap)
{
    if (!utf8 || !dst || dst_cap == 0)
        return 0;
    if (utf8[0] == '\0') {
        dst[0] = L'\0';
        return 1;
    }
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, utf8, -1, dst, (int)dst_cap);
    return n > 0;
}

static void wide_to_utf8(const wchar_t *wide, char *dst, size_t dst_cap)
{
    if (!dst || dst_cap == 0)
        return;
    dst[0] = '\0';
    if (!wide || !*wide)
        return;
    WideCharToMultiByte(CP_UTF8, 0, wide, -1, dst, (int)dst_cap, NULL, NULL);
}

static int valid_feature_name_utf8(const char *utf8, wchar_t *wout, size_t wcap)
{
    if (!utf8 || !*utf8)
        return 0;
    if (!utf8_to_wide(utf8, wout, wcap))
        return 0;
    return valid_name(wout, PRO_NAME_SIZE - 1);
}

/* ========================================================================= */
/*                          JSON Response Helpers                            */
/* ========================================================================= */

static const char *feat_status_name(ProFeatStatus st)
{
    switch (st) {
    case PRO_FEAT_ACTIVE:              return "ACTIVE";
    case PRO_FEAT_INACTIVE:            return "INACTIVE";
    case PRO_FEAT_FAMTAB_SUPPRESSED:   return "FAMTAB_SUPPRESSED";
    case PRO_FEAT_SIMP_REP_SUPPRESSED: return "SIMP_REP_SUPPRESSED";
    case PRO_FEAT_PROG_SUPPRESSED:     return "PROG_SUPPRESSED";
    case PRO_FEAT_SUPPRESSED:          return "SUPPRESSED";
    case PRO_FEAT_UNREGENERATED:       return "UNREGENERATED";
    default:                           return "INVALID";
    }
}

static const char *pattern_status_name(ProPatternStatus st)
{
    switch (st) {
    case PRO_PATTERN_NONE:   return "NONE";
    case PRO_PATTERN_LEADER: return "LEADER";
    case PRO_PATTERN_MEMBER: return "MEMBER";
    case PRO_PATTERN_HEADER: return "HEADER";
    default:                 return "INVALID";
    }
}

static const char *edge_type_name(ProEnttype t)
{
    switch (t) {
    case PRO_ENT_LINE:       return "line";
    case PRO_ENT_ARC:        return "arc";
    case PRO_ENT_CIRCLE:     return "circle";
    case PRO_ENT_SPLINE:     return "spline";
    case PRO_ENT_B_SPLINE:   return "b_spline";
    case PRO_ENT_ELLIPSE:    return "ellipse";
    case PRO_ENT_CMP_CRV:    return "composite";
    default:                 return "other";
    }
}

static void emit_json_line(jbuf_t *b)
{
    if (b->oom || !b->data) {
        puts("{\"ok\":false,\"stage\":\"memory\",\"toolkit_code\":-1,\"created\":false}");
    } else {
        fputs(b->data, stdout);
        putchar('\n');
    }
    fflush(stdout);
}

static void emit_error_ex(
    const char *stage,
    ProError code,
    int created,
    const char *message,
    const ProErrorlist *errors,
    int feature_id,
    const char *feature_status,
    unsigned int status_flags
)
{
    jbuf_t b;
    jb_init(&b);
    jb_char(&b, '{');
    int first = 1;
    jb_key(&b, "ok", &first); jb_bool(&b, 0);
    jb_key(&b, "stage", &first); jb_str(&b, stage ? stage : "error");
    jb_key(&b, "toolkit_code", &first); jb_int(&b, (int)code);
    jb_key(&b, "created", &first); jb_bool(&b, created);
    if (message && *message) {
        jb_key(&b, "message", &first); jb_str(&b, message);
    }
    if (feature_id >= 0) {
        jb_key(&b, "feature_id", &first); jb_int(&b, feature_id);
    }
    if (feature_status && *feature_status) {
        jb_key(&b, "feature_status", &first); jb_str(&b, feature_status);
    }
    if (status_flags != 0) {
        jb_key(&b, "status_flags", &first); jb_uint(&b, status_flags);
    }
    if (errors && errors->error_number > 0 && errors->error_list) {
        jb_key(&b, "error_items", &first);
        jb_char(&b, '[');
        for (int i = 0; i < errors->error_number; ++i) {
            if (i > 0) jb_char(&b, ',');
            jb_raw(&b, "{\"elem_id\":");
            jb_int(&b, errors->error_list[i].err_item_id);
            jb_raw(&b, ",\"error\":");
            jb_int(&b, (int)errors->error_list[i].error);
            jb_char(&b, '}');
        }
        jb_char(&b, ']');
    }
    jb_char(&b, '}');
    emit_json_line(&b);
    jb_free(&b);
}

static void emit_error(const char *stage, ProError code, int created, const char *message)
{
    emit_error_ex(stage, code, created, message, NULL, -1, NULL, 0);
}

/* ========================================================================= */
/*                   Model, Units, and Volume Helpers                        */
/* ========================================================================= */

static int parse_model_spec(const char *raw, ProMdlName stem_out, ProMdlType *type_out)
{
    if (!raw || !*raw)
        return 0;
    size_t len = strlen(raw);
    if (len >= PRO_MDLNAME_SIZE)
        return 0;
    char stem[PRO_MDLNAME_SIZE];
    ProMdlType mtype = PRO_MDL_PART;
    const char *dot = strrchr(raw, '.');
    if (dot) {
        if (_stricmp(dot, ".prt") == 0) {
            mtype = PRO_MDL_PART;
        } else if (_stricmp(dot, ".asm") == 0) {
            mtype = PRO_MDL_ASSEMBLY;
        } else {
            return 0;
        }
        size_t slen = (size_t)(dot - raw);
        if (slen == 0 || slen >= PRO_MDLNAME_SIZE)
            return 0;
        memcpy(stem, raw, slen);
        stem[slen] = '\0';
    } else {
        memcpy(stem, raw, len + 1);
    }
    if (!utf8_to_wide(stem, stem_out, PRO_MDLNAME_SIZE))
        return 0;
    if (!valid_name(stem_out, PRO_MDLNAME_SIZE - 1))
        return 0;
    *type_out = mtype;
    return 1;
}

static ProError resolve_solid(const jval_t *req, ProSolid *solid_out, ProMdlType *type_out, int part_only)
{
    ProMdl mdl = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    const jval_t *mval = jobj_get(req, "model");
    if (mval && mval->type != J_NULL) {
        const char *mstr = NULL;
        if (!jval_as_string(mval, &mstr))
            return PRO_TK_BAD_INPUTS;
        ProMdlName stem;
        if (!parse_model_spec(mstr, stem, &mtype))
            return PRO_TK_BAD_INPUTS;
        if (part_only && mtype != PRO_MDL_PART)
            return PRO_TK_BAD_INPUTS;
        ProError st = ProMdlnameInit(stem, (ProMdlfileType)mtype, &mdl);
        if (st != PRO_TK_NO_ERROR)
            return st;
    } else {
        ProError st = ProMdlCurrentGet(&mdl);
        if (st != PRO_TK_NO_ERROR || !mdl)
            return st == PRO_TK_NO_ERROR ? PRO_TK_E_NOT_FOUND : st;
        st = ProMdlTypeGet(mdl, &mtype);
        if (st != PRO_TK_NO_ERROR)
            return st;
        if (part_only && mtype != PRO_MDL_PART)
            return PRO_TK_INVALID_TYPE;
        if (mtype != PRO_MDL_PART && mtype != PRO_MDL_ASSEMBLY)
            return PRO_TK_INVALID_TYPE;
    }
    *solid_out = (ProSolid)mdl;
    if (type_out)
        *type_out = mtype;
    return PRO_TK_NO_ERROR;
}

static void model_full_name_utf8(ProMdl mdl, ProMdlType mtype, char *out, size_t cap)
{
    ProMdlName wname;
    char stem[PRO_MDLNAME_SIZE * 4] = {0};
    if (ProMdlMdlnameGet(mdl, wname) == PRO_TK_NO_ERROR)
        wide_to_utf8(wname, stem, sizeof(stem));
    const char *ext = (mtype == PRO_MDL_ASSEMBLY) ? ".asm" : ".prt";
    snprintf(out, cap, "%s%s", stem, ext);
}

static double fallback_unit_to_mm(const char *uname)
{
    if (!uname || !*uname) return 1.0;
    if (_stricmp(uname, "mm") == 0 || _stricmp(uname, "millimeter") == 0) return 1.0;
    if (_stricmp(uname, "cm") == 0 || _stricmp(uname, "centimeter") == 0) return 10.0;
    if (_stricmp(uname, "m") == 0 || _stricmp(uname, "meter") == 0) return 1000.0;
    if (_stricmp(uname, "in") == 0 || _stricmp(uname, "inch") == 0) return 25.4;
    if (_stricmp(uname, "ft") == 0 || _stricmp(uname, "foot") == 0) return 304.8;
    if (_stricmp(uname, "micron") == 0 || _stricmp(uname, "um") == 0) return 0.001;
    if (_stricmp(uname, "mil") == 0) return 0.0254;
    return 1.0;
}

static void get_length_unit_to_mm(ProMdl mdl, double *scale_out, char *unit_name, size_t unit_cap)
{
    *scale_out = 1.0;
    if (unit_name && unit_cap > 0)
        snprintf(unit_name, unit_cap, "mm");

    ProUnitsystem usys;
    ProUnititem len_unit;
    if (ProMdlPrincipalunitsystemGet(mdl, &usys) != PRO_TK_NO_ERROR)
        return;
    if (ProUnitsystemUnitGet(&usys, PRO_UNITTYPE_LENGTH, &len_unit) != PRO_TK_NO_ERROR)
        return;

    ProName wuname = {0};
    char uname[128] = {0};
    if (ProUnitNameGet(&len_unit, wuname) == PRO_TK_NO_ERROR) {
        wide_to_utf8(wuname, uname, sizeof(uname));
    } else {
        ProPath expr = {0};
        if (ProUnitExpressionGet(&len_unit, expr) == PRO_TK_NO_ERROR)
            wide_to_utf8(expr, uname, sizeof(uname));
    }
    if (unit_name && unit_cap > 0 && uname[0])
        snprintf(unit_name, unit_cap, "%s", uname);

    ProUnititem mm_unit;
    ProName wmm = L"mm";
    ProUnitConversion conv = {1.0, 0.0};
    if (ProUnitInit(mdl, wmm, &mm_unit) == PRO_TK_NO_ERROR &&
        ProUnitConversionCalculate(&len_unit, &mm_unit, &conv) == PRO_TK_NO_ERROR &&
        isfinite(conv.scale) && conv.scale > 0.0) {
        *scale_out = conv.scale;
    } else {
        *scale_out = fallback_unit_to_mm(uname);
    }
}

static int solid_has_active_geometry(ProSolid solid)
{
    ProSolidBody *bodies = NULL;
    int active = 0;
    if (ProSolidBodiesCollect(solid, &bodies) == PRO_TK_NO_ERROR && bodies) {
        int count = 0;
        if (ProArraySizeGet((ProArray)bodies, &count) == PRO_TK_NO_ERROR) {
            for (int i = 0; i < count; ++i) {
                ProSolidBodyState st = PRO_BODY_STATE_NONE;
                if (ProSolidBodyStateGet(&bodies[i], &st) == PRO_TK_NO_ERROR &&
                    st == PRO_BODY_STATE_ACTIVE) {
                    ++active;
                }
            }
        }
        ProArrayFree((ProArray *)&bodies);
    }
    return active > 0;
}

typedef struct {
    ProSolid solid;
    int found;
    ProName name;
} first_csys_ctx_t;

static ProError find_first_csys_visit(ProCsys csys, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    first_csys_ctx_t *ctx = (first_csys_ctx_t *)app_data;
    ProGeomitem gitem;
    if (ProCsysToGeomitem(ctx->solid, csys, &gitem) == PRO_TK_NO_ERROR) {
        if (ProModelitemNameGet((ProModelitem *)&gitem, ctx->name) == PRO_TK_NO_ERROR && ctx->name[0]) {
            ctx->found = 1;
            return PRO_TK_USER_ABORT;
        }
        ProFeature owner;
        if (ProGeomitemFeatureGet(&gitem, &owner) == PRO_TK_NO_ERROR &&
            ProModelitemNameGet((ProModelitem *)&owner, ctx->name) == PRO_TK_NO_ERROR && ctx->name[0]) {
            ctx->found = 1;
            return PRO_TK_USER_ABORT;
        }
    }
    return PRO_TK_NO_ERROR;
}

static ProError read_solid_volume_mm3(
    ProSolid solid,
    double len_to_mm,
    double *vol_mm3,
    double *area_mm2,
    int *has_solid
)
{
    ProMassProperty mp;
    memset(&mp, 0, sizeof(mp));
    double s2 = len_to_mm * len_to_mm;
    double s3 = s2 * len_to_mm;

    ProError st = ProSolidMassPropertyWithDensityGet(solid, NULL, PRO_MP_DENS_USE_IF_MISSING, 1.0, &mp);
    if (st != PRO_TK_NO_ERROR) {
        first_csys_ctx_t cctx;
        memset(&cctx, 0, sizeof(cctx));
        cctx.solid = solid;
        ProSolidCsysVisit(solid, find_first_csys_visit, NULL, &cctx);
        if (cctx.found) {
            st = ProSolidMassPropertyWithDensityGet(solid, cctx.name, PRO_MP_DENS_USE_IF_MISSING, 1.0, &mp);
        }
    }
    if (st == PRO_TK_NO_ERROR && isfinite(mp.volume) && mp.volume >= 0.0) {
        if (vol_mm3) *vol_mm3 = mp.volume * s3;
        if (area_mm2) *area_mm2 = isfinite(mp.surface_area) ? mp.surface_area * s2 : 0.0;
        if (has_solid) *has_solid = (mp.volume > 0.0) ? 1 : 0;
        return PRO_TK_NO_ERROR;
    }

    /* Fallback: sum per-body mass properties if solid-level CSYS is missing */
    ProSolidBody *bodies = NULL;
    if (ProSolidBodiesCollect(solid, &bodies) == PRO_TK_NO_ERROR && bodies) {
        int bcount = 0;
        double sum_vol = 0.0, sum_area = 0.0;
        int any_ok = 0, any_active = 0;
        if (ProArraySizeGet((ProArray)bodies, &bcount) == PRO_TK_NO_ERROR) {
            for (int i = 0; i < bcount; ++i) {
                ProSolidBodyState bst = PRO_BODY_STATE_NONE;
                if (ProSolidBodyStateGet(&bodies[i], &bst) == PRO_TK_NO_ERROR && bst == PRO_BODY_STATE_ACTIVE) {
                    any_active = 1;
                    ProMassProperty bmp;
                    memset(&bmp, 0, sizeof(bmp));
                    if (ProSolidBodyMassPropertyGet(&bodies[i], NULL, &bmp) == PRO_TK_NO_ERROR &&
                        isfinite(bmp.volume) && bmp.volume >= 0.0) {
                        sum_vol += bmp.volume;
                        if (isfinite(bmp.surface_area))
                            sum_area += bmp.surface_area;
                        any_ok = 1;
                    }
                }
            }
        }
        ProArrayFree((ProArray *)&bodies);
        if (any_ok) {
            if (vol_mm3) *vol_mm3 = sum_vol * s3;
            if (area_mm2) *area_mm2 = sum_area * s2;
            if (has_solid) *has_solid = (sum_vol > 0.0) ? 1 : 0;
            return PRO_TK_NO_ERROR;
        }
        if (!any_active) {
            if (vol_mm3) *vol_mm3 = 0.0;
            if (area_mm2) *area_mm2 = 0.0;
            if (has_solid) *has_solid = 0;
            return PRO_TK_NO_ERROR;
        }
    }

    if (!solid_has_active_geometry(solid)) {
        if (vol_mm3) *vol_mm3 = 0.0;
        if (area_mm2) *area_mm2 = 0.0;
        if (has_solid) *has_solid = 0;
        return PRO_TK_NO_ERROR;
    }
    return st == PRO_TK_NO_ERROR ? PRO_TK_GENERAL_ERROR : st;
}

/* ========================================================================= */
/*                       Element Tree Builder Helpers                        */
/* ========================================================================= */

static ProError elem_add_int(ProElement parent, ProElemId id, int value)
{
    ProElement elem = NULL;
    ProError st = ProElementAlloc(id, &elem);
    if (st == PRO_TK_NO_ERROR) st = ProElementIntegerSet(elem, value);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR && elem) ProElementFree(&elem);
    return st;
}

static ProError elem_add_double(ProElement parent, ProElemId id, double value)
{
    ProElement elem = NULL;
    ProError st = ProElementAlloc(id, &elem);
    if (st == PRO_TK_NO_ERROR) st = ProElementDoubleSet(elem, value);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR && elem) ProElementFree(&elem);
    return st;
}

static ProError elem_add_wstr(ProElement parent, ProElemId id, const wchar_t *value)
{
    ProElement elem = NULL;
    ProError st = ProElementAlloc(id, &elem);
    if (st == PRO_TK_NO_ERROR) st = ProElementWstringSet(elem, (wchar_t *)value);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR && elem) ProElementFree(&elem);
    return st;
}

static ProError elem_add_compound(ProElement parent, ProElemId id, ProElement *out)
{
    ProElement elem = NULL;
    ProError st = ProElementAlloc(id, &elem);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR && elem) {
        ProElementFree(&elem);
        elem = NULL;
    }
    if (out) *out = elem;
    return st;
}

static ProError elem_add_item_ref(ProElement parent, ProElemId id, const ProModelitem *item)
{
    ProSelection sel = NULL;
    ProReference ref = NULL;
    ProElement elem = NULL;
    ProError st = ProSelectionAlloc(NULL, (ProModelitem *)item, &sel);
    if (st == PRO_TK_NO_ERROR) st = ProSelectionToReference(sel, &ref);
    if (st == PRO_TK_NO_ERROR) st = ProElementAlloc(id, &elem);
    if (st == PRO_TK_NO_ERROR) st = ProElementReferenceSet(elem, ref);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR && elem) ProElementFree(&elem);
    if (ref) ProReferenceFree(ref);
    if (sel) ProSelectionFree(&sel);
    return st;
}

static ProError elem_set_or_add_int(ProElement parent, ProElemId id, int value)
{
    ProElempath path = NULL;
    ProElempathItem item;
    item.type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    item.path_item.elem_id = (int)id;
    ProError st = ProElempathAlloc(&path);
    if (st != PRO_TK_NO_ERROR)
        return st;
    st = ProElempathDataSet(path, &item, 1);
    ProElement existing = NULL;
    if (st == PRO_TK_NO_ERROR && ProElemtreeElementGet(parent, path, &existing) == PRO_TK_NO_ERROR && existing) {
        st = ProElementIntegerSet(existing, value);
        ProElempathFree(&path);
        return st;
    }
    ProElempathFree(&path);
    return elem_add_int(parent, id, value);
}

static ProError elem_set_or_add_double(ProElement parent, ProElemId id, double value)
{
    ProElempath path = NULL;
    ProElempathItem item;
    item.type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    item.path_item.elem_id = (int)id;
    ProError st = ProElempathAlloc(&path);
    if (st != PRO_TK_NO_ERROR)
        return st;
    st = ProElempathDataSet(path, &item, 1);
    ProElement existing = NULL;
    if (st == PRO_TK_NO_ERROR && ProElemtreeElementGet(parent, path, &existing) == PRO_TK_NO_ERROR && existing) {
        st = ProElementDoubleSet(existing, value);
        ProElempathFree(&path);
        return st;
    }
    ProElempathFree(&path);
    return elem_add_double(parent, id, value);
}

static ProError elem_get_or_add_compound(ProElement parent, ProElemId id, ProElement *out)
{
    ProElempath path = NULL;
    ProElempathItem item;
    item.type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    item.path_item.elem_id = (int)id;
    ProError st = ProElempathAlloc(&path);
    if (st != PRO_TK_NO_ERROR)
        return st;
    st = ProElempathDataSet(path, &item, 1);
    ProElement existing = NULL;
    if (st == PRO_TK_NO_ERROR && ProElemtreeElementGet(parent, path, &existing) == PRO_TK_NO_ERROR && existing) {
        ProElempathFree(&path);
        *out = existing;
        return PRO_TK_NO_ERROR;
    }
    ProElempathFree(&path);
    return elem_add_compound(parent, id, out);
}

static ProError elem_remove_if_present(ProElement parent, ProElemId id)
{
    ProElempath path = NULL;
    ProElempathItem item;
    item.type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    item.path_item.elem_id = (int)id;
    if (ProElempathAlloc(&path) != PRO_TK_NO_ERROR)
        return PRO_TK_GENERAL_ERROR;
    ProElempathDataSet(path, &item, 1);
    ProElement removed = NULL;
    if (ProElemtreeElementRemove(parent, path, &removed) == PRO_TK_NO_ERROR && removed) {
        ProElementFree(&removed);
    }
    ProElempathFree(&path);
    return PRO_TK_NO_ERROR;
}

static ProError elem_get_by_path2(ProElement root, ProElemId id1, ProElemId id2, ProElement *out)
{
    ProElempath path = NULL;
    ProElempathItem items[2];
    items[0].type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    items[0].path_item.elem_id = (int)id1;
    items[1].type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    items[1].path_item.elem_id = (int)id2;
    ProError st = ProElempathAlloc(&path);
    if (st == PRO_TK_NO_ERROR) st = ProElempathDataSet(path, items, 2);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementGet(root, path, out);
    if (path) ProElempathFree(&path);
    return st;
}

static ProError elem_get_by_path3(ProElement root, ProElemId id1, ProElemId id2, ProElemId id3, ProElement *out)
{
    ProElempath path = NULL;
    ProElempathItem items[3];
    items[0].type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    items[0].path_item.elem_id = (int)id1;
    items[1].type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    items[1].path_item.elem_id = (int)id2;
    items[2].type = PRO_ELEM_PATH_ITEM_TYPE_ID;
    items[2].path_item.elem_id = (int)id3;
    ProError st = ProElempathAlloc(&path);
    if (st == PRO_TK_NO_ERROR) st = ProElempathDataSet(path, items, 3);
    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementGet(root, path, out);
    if (path) ProElempathFree(&path);
    return st;
}

static ProError create_feature_with_opts(
    ProSolid solid,
    ProElement tree,
    ProFeatureCreateOptions opt,
    ProFeature *feat_out,
    ProErrorlist *errors_out
)
{
    ProModelitem owner;
    ProSelection model_sel = NULL;
    ProFeatureCreateOptions *opts = NULL;
    ProError st = ProMdlToModelitem((ProMdl)solid, &owner);
    if (st == PRO_TK_NO_ERROR) st = ProSelectionAlloc(NULL, &owner, &model_sel);
    if (st == PRO_TK_NO_ERROR) st = ProArrayAlloc(0, sizeof(ProFeatureCreateOptions), 1, (ProArray *)&opts);
    if (st == PRO_TK_NO_ERROR) st = ProArrayObjectAdd((ProArray *)&opts, PRO_VALUE_UNUSED, 1, &opt);
    if (st == PRO_TK_NO_ERROR) {
        st = ProFeatureWithoptionsCreate(model_sel, tree, opts, PRO_REGEN_NO_RESOLVE_MODE, feat_out, errors_out);
    }
    if (opts) ProArrayFree((ProArray *)&opts);
    if (model_sel) ProSelectionFree(&model_sel);
    return st;
}

static ProError redefine_feature_with_opts(
    ProFeature *feat,
    ProElement tree,
    ProFeatureCreateOptions opt,
    ProErrorlist *errors_out
)
{
    ProFeatureCreateOptions *opts = NULL;
    ProError st = ProArrayAlloc(0, sizeof(ProFeatureCreateOptions), 1, (ProArray *)&opts);
    if (st == PRO_TK_NO_ERROR) st = ProArrayObjectAdd((ProArray *)&opts, PRO_VALUE_UNUSED, 1, &opt);
    if (st == PRO_TK_NO_ERROR) {
        st = ProFeatureWithoptionsRedefine(NULL, feat, tree, opts, PRO_REGEN_NO_RESOLVE_MODE, errors_out);
    }
    if (opts) ProArrayFree((ProArray *)&opts);
    return st;
}

static void delete_feature_silent(ProSolid solid, int feat_id)
{
    int *ids = NULL;
    ProFeatureDeleteOptions *dopts = NULL;
    ProFeatureDeleteOptions dopt = PRO_FEAT_DELETE_CLIP;
    if (ProArrayAlloc(0, sizeof(int), 1, (ProArray *)&ids) == PRO_TK_NO_ERROR &&
        ProArrayAlloc(0, sizeof(ProFeatureDeleteOptions), 1, (ProArray *)&dopts) == PRO_TK_NO_ERROR) {
        if (ProArrayObjectAdd((ProArray *)&ids, PRO_VALUE_UNUSED, 1, &feat_id) == PRO_TK_NO_ERROR &&
            ProArrayObjectAdd((ProArray *)&dopts, PRO_VALUE_UNUSED, 1, &dopt) == PRO_TK_NO_ERROR) {
            ProFeatureWithoptionsDelete(solid, ids, dopts, PRO_REGEN_NO_RESOLVE_MODE);
        }
    }
    if (ids) ProArrayFree((ProArray *)&ids);
    if (dopts) ProArrayFree((ProArray *)&dopts);
}

/* ========================================================================= */
/*                    Post-Write Regenerate & Readback                       */
/* ========================================================================= */

typedef struct {
    int feature_id;
    char feature_status[64];
    char feature_name[PRO_NAME_SIZE * 4];
    unsigned int status_flags;
    double volume_before_mm3;
    double volume_after_mm3;
    double delta_volume_mm3;
} write_receipt_t;

static int get_item_name_utf8(ProModelitem *item, char *out, size_t cap)
{
    out[0] = '\0';
    ProName wname = {0};
    if (ProModelitemNameGet(item, wname) == PRO_TK_NO_ERROR && wname[0]) {
        wide_to_utf8(wname, out, cap);
        return 1;
    }
    if (ProModelitemDefaultnameGet(item, wname) == PRO_TK_NO_ERROR && wname[0]) {
        wide_to_utf8(wname, out, cap);
        return 1;
    }
    return 0;
}

static int verify_write_receipt(
    ProSolid solid,
    ProFeature *feat,
    double len_to_mm,
    double vol_before_mm3,
    int require_solid,
    write_receipt_t *receipt
)
{
    memset(receipt, 0, sizeof(*receipt));
    receipt->feature_id = feat->id;
    receipt->volume_before_mm3 = vol_before_mm3;

    ProError regen_st = ProSolidRegenerate(solid, PRO_REGEN_NO_RESOLVE_MODE);
    ProFeatStatus fstat = PRO_FEAT_INVALID;
    unsigned int fflags = 0;
    ProFeatureStatusGet(feat, &fstat);
    ProFeatureStatusflagsGet(feat, &fflags);
    const char *fstat_str = feat_status_name(fstat);

    if (regen_st != PRO_TK_NO_ERROR) {
        emit_error_ex("regenerate", regen_st, 1,
                      "ProSolidRegenerate failed after feature creation.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }

    ProBoolean is_incomplete = PRO_B_FALSE;
    if (ProFeatureIsIncomplete(feat, &is_incomplete) == PRO_TK_NO_ERROR && is_incomplete == PRO_B_TRUE) {
        emit_error_ex("feature_failed", PRO_TK_GENERAL_ERROR, 1,
                      "Created feature remains incomplete after regeneration.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }

    unsigned int bad_mask = PRO_FEAT_STAT_FAILED | PRO_FEAT_STAT_CHILD_OF_FAILED |
                            PRO_FEAT_STAT_CHILD_OF_EXT_FAILED | PRO_FEAT_STAT_UNREGENERATED |
                            PRO_FEAT_STAT_INACTIVE;
    if (fstat != PRO_FEAT_ACTIVE || (fflags & bad_mask) != 0) {
        emit_error_ex("feature_failed", PRO_TK_GENERAL_ERROR, 1,
                      "Feature is not ACTIVE or has regeneration failure flags.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }

    int *failed_ids = NULL;
    int *co_failed_ids = NULL;
    ProError fail_st = ProSolidFailedfeaturesList(solid, &failed_ids, &co_failed_ids, NULL);
    int n_failed = 0;
    if (fail_st == PRO_TK_NO_ERROR && failed_ids)
        ProArraySizeGet((ProArray)failed_ids, &n_failed);
    if (failed_ids) ProArrayFree((ProArray *)&failed_ids);
    if (co_failed_ids) ProArrayFree((ProArray *)&co_failed_ids);
    if (n_failed > 0) {
        emit_error_ex("feature_failed", PRO_TK_GENERAL_ERROR, 1,
                      "Model contains failed features after regeneration.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }

    double vol_after = 0.0, area_after = 0.0;
    int has_solid = 0;
    ProError vst = read_solid_volume_mm3(solid, len_to_mm, &vol_after, &area_after, &has_solid);
    if (vst != PRO_TK_NO_ERROR) {
        emit_error_ex("readback", vst, 1,
                      "Could not read solid volume after regeneration.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }
    if (require_solid && !has_solid) {
        emit_error_ex("readback", PRO_TK_GENERAL_ERROR, 1,
                      "Solid volume is zero after creating a solid feature.",
                      NULL, feat->id, fstat_str, fflags);
        return 0;
    }

    receipt->status_flags = fflags;
    snprintf(receipt->feature_status, sizeof(receipt->feature_status), "%s", fstat_str);
    get_item_name_utf8((ProModelitem *)feat, receipt->feature_name, sizeof(receipt->feature_name));
    receipt->volume_after_mm3 = vol_after;
    receipt->delta_volume_mm3 = vol_after - vol_before_mm3;

    ProWindowRepaint(PRO_VALUE_UNUSED);
    return 1;
}

static void append_receipt_fields(jbuf_t *b, int *first, const char *model_name, const write_receipt_t *r)
{
    jb_key(b, "model", first); jb_str(b, model_name);
    jb_key(b, "feature_id", first); jb_int(b, r->feature_id);
    if (r->feature_name[0]) {
        jb_key(b, "feature_name", first); jb_str(b, r->feature_name);
    }
    jb_key(b, "feature_status", first); jb_str(b, r->feature_status);
    jb_key(b, "volume_before_mm3", first); jb_double(b, r->volume_before_mm3);
    jb_key(b, "volume_after_mm3", first); jb_double(b, r->volume_after_mm3);
    jb_key(b, "delta_volume_mm3", first); jb_double(b, r->delta_volume_mm3);
}

/* ========================================================================= */
/*                    Geometry & Reference Resolution                        */
/* ========================================================================= */

typedef struct {
    int found;
    ProModelitem item;
} first_geom_ctx_t;

static ProError capture_first_geom(ProGeomitem *gitem, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    first_geom_ctx_t *ctx = (first_geom_ctx_t *)app_data;
    ctx->item = *gitem;
    ctx->found = 1;
    return PRO_TK_USER_ABORT;
}

static int get_feature_first_geom(ProFeature *feat, ProType gtype, ProModelitem *out)
{
    first_geom_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ProFeatureGeomitemVisit(feat, gtype, capture_first_geom, NULL, &ctx);
    if (ctx.found) {
        *out = ctx.item;
        return 1;
    }
    return 0;
}

typedef struct {
    ProSolid solid;
    const char *target_name;
    int target_feat_type;
    ProType geom_type;
    int found;
    ProModelitem item;
    ProFeature feat;
} find_named_feat_ctx_t;

static ProError find_named_feat_visit(ProFeature *feat, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    find_named_feat_ctx_t *ctx = (find_named_feat_ctx_t *)app_data;
    ProFeatStatus fst = PRO_FEAT_INVALID;
    if (ProFeatureStatusGet(feat, &fst) != PRO_TK_NO_ERROR || fst != PRO_FEAT_ACTIVE)
        return PRO_TK_NO_ERROR;
    ProFeattype ftype = 0;
    if (ProFeatureTypeGet(feat, &ftype) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    if (ctx->target_feat_type >= 0 && ftype != ctx->target_feat_type)
        return PRO_TK_NO_ERROR;

    char fname[PRO_NAME_SIZE * 4] = {0};
    get_item_name_utf8((ProModelitem *)feat, fname, sizeof(fname));
    int matched = (_stricmp(fname, ctx->target_name) == 0);

    ProModelitem gitem;
    int has_geom = get_feature_first_geom(feat, ctx->geom_type, &gitem);
    if (!matched && has_geom) {
        char gname[PRO_NAME_SIZE * 4] = {0};
        get_item_name_utf8(&gitem, gname, sizeof(gname));
        if (_stricmp(gname, ctx->target_name) == 0)
            matched = 1;
    }
    if (matched && has_geom) {
        ctx->found = 1;
        ctx->feat = *feat;
        ctx->item = gitem;
        return PRO_TK_USER_ABORT;
    }
    return PRO_TK_NO_ERROR;
}

static int find_datum_plane_by_name(ProSolid solid, const char *name, ProModelitem *surf_out)
{
    find_named_feat_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.solid = solid;
    ctx.target_name = name;
    ctx.target_feat_type = PRO_FEAT_DATUM;
    ctx.geom_type = PRO_SURFACE;
    ProSolidFeatVisit(solid, find_named_feat_visit, NULL, &ctx);
    if (ctx.found) {
        *surf_out = ctx.item;
        return 1;
    }
    return 0;
}

static int verify_surface_is_planar(ProSolid solid, const ProModelitem *item)
{
    ProSurface surf = NULL;
    if (ProSurfaceInit((ProMdl)solid, item->id, &surf) != PRO_TK_NO_ERROR)
        return 0;
    ProSrftype stype = PRO_SRF_NONE;
    if (ProSurfaceTypeGet(surf, &stype) != PRO_TK_NO_ERROR)
        return 0;
    return stype == PRO_SRF_PLANE;
}

static int get_plane_frame(
    ProSolid solid,
    const ProModelitem *surf_item,
    double origin[3],
    double e1[3],
    double e2[3],
    double normal[3]
)
{
    ProSurface surf = NULL;
    if (ProSurfaceInit((ProMdl)solid, surf_item->id, &surf) != PRO_TK_NO_ERROR)
        return 0;
    ProGeomitemdata *gdata = NULL;
    if (ProSurfaceDataGet(surf, &gdata) != PRO_TK_NO_ERROR || !gdata)
        return 0;
    ProSurfacedata *sdata = PRO_SURF_DATA(gdata);
    int ok = 0;
    if (sdata && sdata->type == PRO_SRF_PLANE) {
        memcpy(origin, sdata->srf_shape.plane.origin, 3 * sizeof(double));
        memcpy(e1, sdata->srf_shape.plane.e1, 3 * sizeof(double));
        memcpy(e2, sdata->srf_shape.plane.e2, 3 * sizeof(double));
        memcpy(normal, sdata->srf_shape.plane.e3, 3 * sizeof(double));
        /* If solid face has inward surface parametrization, flip normal to outward */
        if (sdata->orient == PRO_SURF_ORIENT_IN) {
            normal[0] = -normal[0];
            normal[1] = -normal[1];
            normal[2] = -normal[2];
        }
        ok = 1;
    }
    ProGeomitemdataFree(&gdata);
    return ok;
}

static ProError resolve_planar_ref(ProSolid solid, const jval_t *ref, ProModelitem *out)
{
    if (!ref)
        return PRO_TK_BAD_INPUTS;
    if (ref->type == J_STRING) {
        return find_datum_plane_by_name(solid, ref->u.string, out) ? PRO_TK_NO_ERROR : PRO_TK_E_NOT_FOUND;
    }
    if (ref->type != J_OBJECT)
        return PRO_TK_BAD_INPUTS;

    const char *dname = NULL;
    int sid = -1, fid = -1;
    if (jobj_get_string(ref, "datum_name", &dname)) {
        return find_datum_plane_by_name(solid, dname, out) ? PRO_TK_NO_ERROR : PRO_TK_E_NOT_FOUND;
    }
    if (jobj_get_int(ref, "surface_id", &sid) && sid >= 0) {
        ProError st = ProModelitemInit((ProMdl)solid, sid, PRO_SURFACE, out);
        if (st != PRO_TK_NO_ERROR)
            return st;
        return verify_surface_is_planar(solid, out) ? PRO_TK_NO_ERROR : PRO_TK_INVALID_TYPE;
    }
    if (jobj_get_int(ref, "feature_id", &fid) && fid >= 0) {
        ProFeature feat;
        ProError st = ProFeatureInit(solid, fid, &feat);
        if (st != PRO_TK_NO_ERROR)
            return st;
        if (!get_feature_first_geom(&feat, PRO_SURFACE, out))
            return PRO_TK_E_NOT_FOUND;
        return verify_surface_is_planar(solid, out) ? PRO_TK_NO_ERROR : PRO_TK_INVALID_TYPE;
    }
    return PRO_TK_BAD_INPUTS;
}

static ProError resolve_orient_ref(ProSolid solid, const jval_t *ref, ProModelitem *out)
{
    if (!ref)
        return PRO_TK_BAD_INPUTS;
    if (ref->type == J_OBJECT) {
        int eid = -1;
        if (jobj_get_int(ref, "edge_id", &eid) && eid >= 0)
            return ProModelitemInit((ProMdl)solid, eid, PRO_EDGE, out);
    }
    return resolve_planar_ref(solid, ref, out);
}

static ProError resolve_axis_ref(ProSolid solid, const jval_t *ref, ProModelitem *out)
{
    if (!ref)
        return PRO_TK_BAD_INPUTS;
    if (ref->type == J_STRING) {
        ProName wname;
        if (utf8_to_wide(ref->u.string, wname, PRO_NAME_SIZE) &&
            ProModelitemByNameInit((ProMdl)solid, PRO_AXIS, wname, out) == PRO_TK_NO_ERROR) {
            return PRO_TK_NO_ERROR;
        }
        find_named_feat_ctx_t ctx;
        memset(&ctx, 0, sizeof(ctx));
        ctx.solid = solid;
        ctx.target_name = ref->u.string;
        ctx.target_feat_type = PRO_FEAT_DATUM_AXIS;
        ctx.geom_type = PRO_AXIS;
        ProSolidFeatVisit(solid, find_named_feat_visit, NULL, &ctx);
        if (ctx.found) {
            *out = ctx.item;
            return PRO_TK_NO_ERROR;
        }
        return PRO_TK_E_NOT_FOUND;
    }
    if (ref->type != J_OBJECT)
        return PRO_TK_BAD_INPUTS;

    int aid = -1, fid = -1;
    const char *aname = NULL;
    if (jobj_get_int(ref, "axis_id", &aid) && aid >= 0)
        return ProModelitemInit((ProMdl)solid, aid, PRO_AXIS, out);
    if (jobj_get_string(ref, "axis_name", &aname) || jobj_get_string(ref, "datum_name", &aname)) {
        jval_t tmp;
        tmp.type = J_STRING;
        tmp.u.string = (char *)aname;
        return resolve_axis_ref(solid, &tmp, out);
    }
    if (jobj_get_int(ref, "feature_id", &fid) && fid >= 0) {
        ProFeature feat;
        ProError st = ProFeatureInit(solid, fid, &feat);
        if (st != PRO_TK_NO_ERROR)
            return st;
        return get_feature_first_geom(&feat, PRO_AXIS, out) ? PRO_TK_NO_ERROR : PRO_TK_E_NOT_FOUND;
    }
    return PRO_TK_BAD_INPUTS;
}

static ProError resolve_direction_ref(ProSolid solid, const jval_t *ref, ProModelitem *out)
{
    if (!ref)
        return PRO_TK_BAD_INPUTS;
    if (ref->type == J_STRING) {
        if (find_datum_plane_by_name(solid, ref->u.string, out))
            return PRO_TK_NO_ERROR;
        return resolve_axis_ref(solid, ref, out);
    }
    if (ref->type != J_OBJECT)
        return PRO_TK_BAD_INPUTS;
    int id = -1;
    if (jobj_get_int(ref, "axis_id", &id) || jobj_get_string(ref, "axis_name", &(const char *){NULL}))
        return resolve_axis_ref(solid, ref, out);
    if (jobj_get_int(ref, "edge_id", &id) && id >= 0)
        return ProModelitemInit((ProMdl)solid, id, PRO_EDGE, out);
    if (jobj_get_int(ref, "surface_id", &id) && id >= 0)
        return ProModelitemInit((ProMdl)solid, id, PRO_SURFACE, out);
    if (jobj_get_string(ref, "datum_name", &(const char *){NULL})) {
        ProError st = resolve_planar_ref(solid, ref, out);
        if (st == PRO_TK_NO_ERROR)
            return st;
        return resolve_axis_ref(solid, ref, out);
    }
    if (jobj_get_int(ref, "feature_id", &id) && id >= 0) {
        ProFeature feat;
        ProError st = ProFeatureInit(solid, id, &feat);
        if (st != PRO_TK_NO_ERROR)
            return st;
        ProFeattype ftype = 0;
        if (ProFeatureTypeGet(&feat, &ftype) == PRO_TK_NO_ERROR) {
            if (ftype == PRO_FEAT_DATUM && get_feature_first_geom(&feat, PRO_SURFACE, out))
                return PRO_TK_NO_ERROR;
            if (ftype == PRO_FEAT_DATUM_AXIS && get_feature_first_geom(&feat, PRO_AXIS, out))
                return PRO_TK_NO_ERROR;
        }
        return PRO_TK_E_NOT_FOUND;
    }
    return PRO_TK_BAD_INPUTS;
}

typedef struct {
    ProSolid solid;
    double sk_normal[3];
    int has_normal2;
    double sk_normal2[3];
    int exclude_surf_id;
    int exclude_surf_id2;
    int found;
    double best_score;
    ProModelitem best_item;
} auto_orient_ctx_t;

static ProError auto_orient_datum_visit(ProFeature *feat, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    auto_orient_ctx_t *ctx = (auto_orient_ctx_t *)app_data;
    ProFeatStatus fst = PRO_FEAT_INVALID;
    ProFeattype ftype = 0;
    if (ProFeatureStatusGet(feat, &fst) != PRO_TK_NO_ERROR || fst != PRO_FEAT_ACTIVE)
        return PRO_TK_NO_ERROR;
    if (ProFeatureTypeGet(feat, &ftype) != PRO_TK_NO_ERROR || ftype != PRO_FEAT_DATUM)
        return PRO_TK_NO_ERROR;

    ProModelitem gitem;
    if (!get_feature_first_geom(feat, PRO_SURFACE, &gitem))
        return PRO_TK_NO_ERROR;
    if (gitem.id == ctx->exclude_surf_id || gitem.id == ctx->exclude_surf_id2)
        return PRO_TK_NO_ERROR;

    double o[3], e1[3], e2[3], n[3];
    if (!get_plane_frame(ctx->solid, &gitem, o, e1, e2, n))
        return PRO_TK_NO_ERROR;
    double dot = fabs(n[0] * ctx->sk_normal[0] + n[1] * ctx->sk_normal[1] + n[2] * ctx->sk_normal[2]);
    if (dot > 0.05)
        return PRO_TK_NO_ERROR;
    if (ctx->has_normal2) {
        double dot2 = fabs(n[0] * ctx->sk_normal2[0] + n[1] * ctx->sk_normal2[1] + n[2] * ctx->sk_normal2[2]);
        if (dot2 > 0.05)
            return PRO_TK_NO_ERROR;
    }

    /* Prefer RIGHT (+X), then TOP (+Y), then FRONT (+Z) for deterministic sketch axes */
    double score = 3.0 * fabs(n[0]) + 2.0 * fabs(n[1]) + 1.0 * fabs(n[2]) - dot;
    if (!ctx->found || score > ctx->best_score) {
        ctx->found = 1;
        ctx->best_score = score;
        ctx->best_item = gitem;
    }
    return PRO_TK_NO_ERROR;
}

static int find_second_perp_plane(
    ProSolid solid,
    const ProModelitem *sketch_plane,
    const ProModelitem *orient_ref,
    ProModelitem *second_out
)
{
    double o1[3], e1_1[3], e2_1[3], skn[3];
    double o2[3], e1_2[3], e2_2[3], on[3];
    if (!get_plane_frame(solid, sketch_plane, o1, e1_1, e2_1, skn))
        return 0;
    if (orient_ref->type != PRO_SURFACE || !get_plane_frame(solid, orient_ref, o2, e1_2, e2_2, on))
        return 0;

    auto_orient_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.solid = solid;
    memcpy(ctx.sk_normal, skn, sizeof(skn));
    ctx.has_normal2 = 1;
    memcpy(ctx.sk_normal2, on, sizeof(on));
    ctx.exclude_surf_id = sketch_plane->id;
    ctx.exclude_surf_id2 = orient_ref->id;
    ProSolidFeatVisit(solid, auto_orient_datum_visit, NULL, &ctx);
    if (ctx.found) {
        *second_out = ctx.best_item;
        return 1;
    }
    return 0;
}

static int auto_select_orient_plane(
    ProSolid solid,
    const ProModelitem *sketch_plane,
    ProModelitem *orient_out,
    ProModelitem *second_perp_out,
    int *has_second_out
)
{
    double o[3], e1[3], e2[3], skn[3];
    if (!get_plane_frame(solid, sketch_plane, o, e1, e2, skn))
        return 0;

    auto_orient_ctx_t ctx;
    memset(&ctx, 0, sizeof(ctx));
    ctx.solid = solid;
    memcpy(ctx.sk_normal, skn, sizeof(skn));
    ctx.exclude_surf_id = sketch_plane->id;
    ctx.exclude_surf_id2 = -1;
    ProSolidFeatVisit(solid, auto_orient_datum_visit, NULL, &ctx);
    if (!ctx.found)
        return 0;

    *orient_out = ctx.best_item;
    if (second_perp_out && has_second_out) {
        *has_second_out = find_second_perp_plane(solid, sketch_plane, orient_out, second_perp_out);
    }
    return 1;
}

/* ========================================================================= */
/*                    OP 1: inspect_references                               */
/* ========================================================================= */

typedef struct {
    ProSolid solid;
    double len_to_mm;
    jbuf_t *jb_features;
    int first_feature;
    int feature_count;
    jbuf_t *jb_planes;
    int first_plane;
    int plane_count;
    jbuf_t *jb_components;
    int first_component;
    int component_count;
} feat_inspect_ctx_t;

static ProError inspect_feat_visit(ProFeature *feat, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    feat_inspect_ctx_t *ctx = (feat_inspect_ctx_t *)app_data;

    ProBoolean visible = PRO_B_TRUE;
    ProFeatureVisibilityGet(feat, &visible);
    if (!visible)
        return PRO_TK_NO_ERROR;

    ProFeattype ftype = 0;
    ProFeatStatus fstat = PRO_FEAT_INVALID;
    ProPatternStatus pstat = PRO_PATTERN_NONE;
    ProName tname = {0};
    char fname[PRO_NAME_SIZE * 4] = {0};
    char ftname[PRO_NAME_SIZE * 4] = {0};

    ProFeatureTypeGet(feat, &ftype);
    ProFeatureStatusGet(feat, &fstat);
    ProFeaturePatternStatusGet(feat, &pstat);
    if (ProFeatureTypenameGet(feat, tname) == PRO_TK_NO_ERROR)
        wide_to_utf8(tname, ftname, sizeof(ftname));
    get_item_name_utf8((ProModelitem *)feat, fname, sizeof(fname));

    if (!ctx->first_feature) jb_char(ctx->jb_features, ',');
    ctx->first_feature = 0;
    ++ctx->feature_count;
    jb_char(ctx->jb_features, '{');
    int ff = 1;
    jb_key(ctx->jb_features, "feature_id", &ff); jb_int(ctx->jb_features, feat->id);
    jb_key(ctx->jb_features, "name", &ff); jb_str(ctx->jb_features, fname);
    jb_key(ctx->jb_features, "type", &ff); jb_str(ctx->jb_features, ftname);
    jb_key(ctx->jb_features, "type_code", &ff); jb_int(ctx->jb_features, (int)ftype);
    jb_key(ctx->jb_features, "status", &ff); jb_str(ctx->jb_features, feat_status_name(fstat));
    jb_key(ctx->jb_features, "pattern_status", &ff); jb_str(ctx->jb_features, pattern_status_name(pstat));
    jb_char(ctx->jb_features, '}');

    /* Collect active datum planes */
    if (ftype == PRO_FEAT_DATUM && fstat == PRO_FEAT_ACTIVE) {
        ProModelitem surf_item;
        if (get_feature_first_geom(feat, PRO_SURFACE, &surf_item)) {
            double o[3] = {0}, e1[3] = {0}, e2[3] = {0}, n[3] = {0};
            if (get_plane_frame(ctx->solid, &surf_item, o, e1, e2, n)) {
                double o_mm[3] = {o[0] * ctx->len_to_mm, o[1] * ctx->len_to_mm, o[2] * ctx->len_to_mm};
                if (!ctx->first_plane) jb_char(ctx->jb_planes, ',');
                ctx->first_plane = 0;
                ++ctx->plane_count;
                jb_char(ctx->jb_planes, '{');
                int pf = 1;
                jb_key(ctx->jb_planes, "feature_id", &pf); jb_int(ctx->jb_planes, feat->id);
                jb_key(ctx->jb_planes, "surface_id", &pf); jb_int(ctx->jb_planes, surf_item.id);
                jb_key(ctx->jb_planes, "name", &pf); jb_str(ctx->jb_planes, fname);
                jb_key(ctx->jb_planes, "origin_mm", &pf); jb_vec3(ctx->jb_planes, o_mm);
                jb_key(ctx->jb_planes, "normal", &pf); jb_vec3(ctx->jb_planes, n);
                jb_key(ctx->jb_planes, "e1", &pf); jb_vec3(ctx->jb_planes, e1);
                jb_key(ctx->jb_planes, "e2", &pf); jb_vec3(ctx->jb_planes, e2);
                jb_char(ctx->jb_planes, '}');
            }
        }
    }

    /* Collect assembly components */
    if (ftype == PRO_FEAT_COMPONENT && ctx->jb_components) {
        ProMdl comp_mdl = NULL;
        char comp_name[PRO_MDLNAME_SIZE * 4] = {0};
        if (ProAsmcompMdlGet((ProAsmcomp *)feat, &comp_mdl) == PRO_TK_NO_ERROR && comp_mdl) {
            ProMdlType cmtype = PRO_MDL_PART;
            ProMdlTypeGet(comp_mdl, &cmtype);
            model_full_name_utf8(comp_mdl, cmtype, comp_name, sizeof(comp_name));
        }
        if (!ctx->first_component) jb_char(ctx->jb_components, ',');
        ctx->first_component = 0;
        ++ctx->component_count;
        jb_char(ctx->jb_components, '{');
        int cf = 1;
        jb_key(ctx->jb_components, "feature_id", &cf); jb_int(ctx->jb_components, feat->id);
        jb_key(ctx->jb_components, "model", &cf); jb_str(ctx->jb_components, comp_name);
        jb_key(ctx->jb_components, "status", &cf); jb_str(ctx->jb_components, feat_status_name(fstat));
        jb_char(ctx->jb_components, '}');
    }
    return PRO_TK_NO_ERROR;
}

typedef struct {
    ProSolid solid;
    double len_to_mm;
    jbuf_t *jb;
    int first;
    int count;
} axis_inspect_ctx_t;

static ProError inspect_axis_visit(ProAxis axis, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    axis_inspect_ctx_t *ctx = (axis_inspect_ctx_t *)app_data;

    int aid = -1;
    if (ProAxisIdGet(axis, &aid) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;

    ProGeomitem gitem;
    int owner_fid = -1;
    char aname[PRO_NAME_SIZE * 4] = {0};
    if (ProAxisToGeomitem(ctx->solid, axis, &gitem) == PRO_TK_NO_ERROR) {
        ProBoolean inactive = PRO_B_FALSE;
        if (ProGeomitemIsInactive(&gitem, &inactive) == PRO_TK_NO_ERROR && inactive == PRO_B_TRUE)
            return PRO_TK_NO_ERROR;
        get_item_name_utf8((ProModelitem *)&gitem, aname, sizeof(aname));
        ProFeature owner_feat;
        if (ProGeomitemFeatureGet(&gitem, &owner_feat) == PRO_TK_NO_ERROR) {
            owner_fid = owner_feat.id;
            if (!aname[0])
                get_item_name_utf8((ProModelitem *)&owner_feat, aname, sizeof(aname));
        }
    }

    double origin_mm[3] = {0, 0, 0};
    double dir[3] = {0, 0, 1};
    ProGeomitemdata *gdata = NULL;
    if (ProAxisDataGet(axis, &gdata) == PRO_TK_NO_ERROR && gdata) {
        ProCurvedata *cdata = PRO_CURVE_DATA(gdata);
        if (cdata && cdata->line.type == PRO_ENT_LINE) {
            double p1[3], p2[3];
            memcpy(p1, cdata->line.end1, sizeof(p1));
            memcpy(p2, cdata->line.end2, sizeof(p2));
            origin_mm[0] = p1[0] * ctx->len_to_mm;
            origin_mm[1] = p1[1] * ctx->len_to_mm;
            origin_mm[2] = p1[2] * ctx->len_to_mm;
            double dx = p2[0] - p1[0], dy = p2[1] - p1[1], dz = p2[2] - p1[2];
            double norm = sqrt(dx * dx + dy * dy + dz * dz);
            if (norm > 1e-12) {
                dir[0] = dx / norm;
                dir[1] = dy / norm;
                dir[2] = dz / norm;
            }
        }
        ProGeomitemdataFree(&gdata);
    }

    if (!ctx->first) jb_char(ctx->jb, ',');
    ctx->first = 0;
    ++ctx->count;
    jb_char(ctx->jb, '{');
    int af = 1;
    jb_key(ctx->jb, "axis_id", &af); jb_int(ctx->jb, aid);
    jb_key(ctx->jb, "feature_id", &af); jb_int(ctx->jb, owner_fid);
    jb_key(ctx->jb, "name", &af); jb_str(ctx->jb, aname);
    jb_key(ctx->jb, "origin_mm", &af); jb_vec3(ctx->jb, origin_mm);
    jb_key(ctx->jb, "direction", &af); jb_vec3(ctx->jb, dir);
    jb_char(ctx->jb, '}');
    return PRO_TK_NO_ERROR;
}

typedef struct {
    ProSolid solid;
    double len_to_mm;
    jbuf_t *jb;
    int first;
    int count;
} csys_inspect_ctx_t;

static ProError inspect_csys_visit(ProCsys csys, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    csys_inspect_ctx_t *ctx = (csys_inspect_ctx_t *)app_data;

    int cid = -1;
    if (ProCsysIdGet(csys, &cid) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;

    ProGeomitem gitem;
    int owner_fid = -1;
    char cname[PRO_NAME_SIZE * 4] = {0};
    if (ProCsysToGeomitem(ctx->solid, csys, &gitem) == PRO_TK_NO_ERROR) {
        ProBoolean inactive = PRO_B_FALSE;
        if (ProGeomitemIsInactive(&gitem, &inactive) == PRO_TK_NO_ERROR && inactive == PRO_B_TRUE)
            return PRO_TK_NO_ERROR;
        get_item_name_utf8((ProModelitem *)&gitem, cname, sizeof(cname));
        ProFeature owner_feat;
        if (ProGeomitemFeatureGet(&gitem, &owner_feat) == PRO_TK_NO_ERROR) {
            owner_fid = owner_feat.id;
            if (!cname[0])
                get_item_name_utf8((ProModelitem *)&owner_feat, cname, sizeof(cname));
        }
    }

    double origin_mm[3] = {0}, xv[3] = {1, 0, 0}, yv[3] = {0, 1, 0}, zv[3] = {0, 0, 1};
    ProGeomitemdata *gdata = NULL;
    if (ProCsysDataGet(csys, &gdata) == PRO_TK_NO_ERROR && gdata) {
        ProCsysdata *cd = PRO_CSYS_DATA(gdata);
        if (cd) {
            origin_mm[0] = cd->origin[0] * ctx->len_to_mm;
            origin_mm[1] = cd->origin[1] * ctx->len_to_mm;
            origin_mm[2] = cd->origin[2] * ctx->len_to_mm;
            memcpy(xv, cd->x_vector, sizeof(xv));
            memcpy(yv, cd->y_vector, sizeof(yv));
            memcpy(zv, cd->z_vector, sizeof(zv));
        }
        ProGeomitemdataFree(&gdata);
    }

    if (!ctx->first) jb_char(ctx->jb, ',');
    ctx->first = 0;
    ++ctx->count;
    jb_char(ctx->jb, '{');
    int cf = 1;
    jb_key(ctx->jb, "csys_id", &cf); jb_int(ctx->jb, cid);
    jb_key(ctx->jb, "feature_id", &cf); jb_int(ctx->jb, owner_fid);
    jb_key(ctx->jb, "name", &cf); jb_str(ctx->jb, cname);
    jb_key(ctx->jb, "origin_mm", &cf); jb_vec3(ctx->jb, origin_mm);
    jb_key(ctx->jb, "x_axis", &cf); jb_vec3(ctx->jb, xv);
    jb_key(ctx->jb, "y_axis", &cf); jb_vec3(ctx->jb, yv);
    jb_key(ctx->jb, "z_axis", &cf); jb_vec3(ctx->jb, zv);
    jb_char(ctx->jb, '}');
    return PRO_TK_NO_ERROR;
}

typedef struct {
    int *ids;
    int count;
    int cap;
} int_set_t;

static int int_set_contains(const int_set_t *s, int id)
{
    for (int i = 0; i < s->count; ++i) {
        if (s->ids[i] == id)
            return 1;
    }
    return 0;
}

static int int_set_add(int_set_t *s, int id)
{
    if (int_set_contains(s, id))
        return 0;
    if (s->count == s->cap) {
        int ncap = s->cap ? s->cap * 2 : 64;
        int *nids = (int *)realloc(s->ids, (size_t)ncap * sizeof(int));
        if (!nids)
            return 0;
        s->ids = nids;
        s->cap = ncap;
    }
    s->ids[s->count++] = id;
    return 1;
}

typedef struct {
    ProSolid solid;
    double len_to_mm;
    int max_surfaces;
    int include_edges;
    int max_edges;
    jbuf_t *jb_surfaces;
    int first_surface;
    int total_surfaces;
    int planar_surface_count;
    jbuf_t *jb_edges;
    int first_edge;
    int edge_count;
    int_set_t seen_edges;
} surf_edge_inspect_ctx_t;

static ProError inspect_contour_edge_visit(ProEdge edge, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    surf_edge_inspect_ctx_t *ctx = (surf_edge_inspect_ctx_t *)app_data;
    if (ctx->edge_count >= ctx->max_edges)
        return PRO_TK_NO_ERROR;

    int eid = -1;
    if (ProEdgeIdGet(edge, &eid) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    if (!int_set_add(&ctx->seen_edges, eid))
        return PRO_TK_NO_ERROR;

    ProEnttype etype = PRO_ENT_NONE;
    ProEdgeTypeGet(edge, &etype);
    double length = 0.0;
    ProEdgeLengthEval(edge, &length);
    ProVector p0 = {0}, p5 = {0}, p1 = {0};
    ProVector d1 = {0}, d2 = {0}, dir = {0};
    ProEdgeXyzdataEval(edge, 0.0, p0, d1, d2, dir);
    ProEdgeXyzdataEval(edge, 0.5, p5, d1, d2, dir);
    ProEdgeXyzdataEval(edge, 1.0, p1, d1, d2, dir);

    double s = ctx->len_to_mm;
    double start_mm[3] = {p0[0] * s, p0[1] * s, p0[2] * s};
    double mid_mm[3]   = {p5[0] * s, p5[1] * s, p5[2] * s};
    double end_mm[3]   = {p1[0] * s, p1[1] * s, p1[2] * s};

    ProEdge ne1 = NULL, ne2 = NULL;
    ProSurface nf1 = NULL, nf2 = NULL;
    int s1 = -1, s2 = -1;
    if (ProEdgeNeighborsGet(edge, &ne1, &ne2, &nf1, &nf2) == PRO_TK_NO_ERROR) {
        if (nf1) ProSurfaceIdGet(nf1, &s1);
        if (nf2) ProSurfaceIdGet(nf2, &s2);
    }

    if (!ctx->first_edge) jb_char(ctx->jb_edges, ',');
    ctx->first_edge = 0;
    ++ctx->edge_count;
    jb_char(ctx->jb_edges, '{');
    int ef = 1;
    jb_key(ctx->jb_edges, "edge_id", &ef); jb_int(ctx->jb_edges, eid);
    jb_key(ctx->jb_edges, "edge_type", &ef); jb_str(ctx->jb_edges, edge_type_name(etype));
    jb_key(ctx->jb_edges, "length_mm", &ef); jb_double(ctx->jb_edges, length * s);
    jb_key(ctx->jb_edges, "start_mm", &ef); jb_vec3(ctx->jb_edges, start_mm);
    jb_key(ctx->jb_edges, "midpoint_mm", &ef); jb_vec3(ctx->jb_edges, mid_mm);
    jb_key(ctx->jb_edges, "end_mm", &ef); jb_vec3(ctx->jb_edges, end_mm);
    jb_key(ctx->jb_edges, "adjacent_surface_ids", &ef);
    jb_char(ctx->jb_edges, '[');
    if (s1 >= 0) {
        jb_int(ctx->jb_edges, s1);
        if (s2 >= 0) {
            jb_char(ctx->jb_edges, ',');
            jb_int(ctx->jb_edges, s2);
        }
    } else if (s2 >= 0) {
        jb_int(ctx->jb_edges, s2);
    }
    jb_char(ctx->jb_edges, ']');
    jb_char(ctx->jb_edges, '}');
    return PRO_TK_NO_ERROR;
}

typedef struct {
    ProSurface surf;
    surf_edge_inspect_ctx_t *parent;
} contour_wrap_ctx_t;

static ProError inspect_contour_visit(ProContour contour, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    contour_wrap_ctx_t *w = (contour_wrap_ctx_t *)app_data;
    ProContourEdgeVisit(w->surf, contour, inspect_contour_edge_visit, NULL, w->parent);
    return PRO_TK_NO_ERROR;
}

static ProError inspect_surface_visit(ProSurface surf, ProError status, ProAppData app_data)
{
    if (status != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    surf_edge_inspect_ctx_t *ctx = (surf_edge_inspect_ctx_t *)app_data;

    int sid = -1;
    if (ProSurfaceIdGet(surf, &sid) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;

    ProGeomitem gitem;
    int owner_fid = -1;
    ProFeattype owner_ftype = 0;
    char sname[PRO_NAME_SIZE * 4] = {0};
    if (ProSurfaceToGeomitem(ctx->solid, surf, &gitem) == PRO_TK_NO_ERROR) {
        ProBoolean inactive = PRO_B_FALSE;
        if (ProGeomitemIsInactive(&gitem, &inactive) == PRO_TK_NO_ERROR && inactive == PRO_B_TRUE)
            return PRO_TK_NO_ERROR;
        get_item_name_utf8((ProModelitem *)&gitem, sname, sizeof(sname));
        ProFeature owner_feat;
        if (ProGeomitemFeatureGet(&gitem, &owner_feat) == PRO_TK_NO_ERROR) {
            owner_fid = owner_feat.id;
            ProFeatureTypeGet(&owner_feat, &owner_ftype);
        }
    }
    if (owner_ftype == PRO_FEAT_DATUM)
        return PRO_TK_NO_ERROR;

    ++ctx->total_surfaces;

    if (ctx->include_edges && ctx->edge_count < ctx->max_edges) {
        contour_wrap_ctx_t wrap = {surf, ctx};
        ProSurfaceContourVisit(surf, inspect_contour_visit, NULL, &wrap);
    }

    ProSrftype stype = PRO_SRF_NONE;
    if (ProSurfaceTypeGet(surf, &stype) != PRO_TK_NO_ERROR || stype != PRO_SRF_PLANE)
        return PRO_TK_NO_ERROR;

    if (ctx->planar_surface_count >= ctx->max_surfaces)
        return PRO_TK_NO_ERROR;

    double area = 0.0;
    ProSurfaceAreaEval(surf, &area);
    double s = ctx->len_to_mm;

    ProGeomitemdata *gdata = NULL;
    if (ProSurfaceDataGet(surf, &gdata) != PRO_TK_NO_ERROR || !gdata)
        return PRO_TK_NO_ERROR;
    ProSurfacedata *sdata = PRO_SURF_DATA(gdata);
    if (!sdata || sdata->type != PRO_SRF_PLANE) {
        ProGeomitemdataFree(&gdata);
        return PRO_TK_NO_ERROR;
    }

    double origin_mm[3] = {
        sdata->srf_shape.plane.origin[0] * s,
        sdata->srf_shape.plane.origin[1] * s,
        sdata->srf_shape.plane.origin[2] * s
    };
    double e1[3], e2[3], normal[3];
    memcpy(e1, sdata->srf_shape.plane.e1, sizeof(e1));
    memcpy(e2, sdata->srf_shape.plane.e2, sizeof(e2));
    memcpy(normal, sdata->srf_shape.plane.e3, sizeof(normal));
    if (sdata->orient == PRO_SURF_ORIENT_IN) {
        normal[0] = -normal[0];
        normal[1] = -normal[1];
        normal[2] = -normal[2];
    }
    double bmin_mm[3] = {sdata->xyz_min[0] * s, sdata->xyz_min[1] * s, sdata->xyz_min[2] * s};
    double bmax_mm[3] = {sdata->xyz_max[0] * s, sdata->xyz_max[1] * s, sdata->xyz_max[2] * s};
    double center_mm[3] = {
        0.5 * (bmin_mm[0] + bmax_mm[0]),
        0.5 * (bmin_mm[1] + bmax_mm[1]),
        0.5 * (bmin_mm[2] + bmax_mm[2])
    };
    ProGeomitemdataFree(&gdata);

    if (!ctx->first_surface) jb_char(ctx->jb_surfaces, ',');
    ctx->first_surface = 0;
    ++ctx->planar_surface_count;
    jb_char(ctx->jb_surfaces, '{');
    int sf = 1;
    jb_key(ctx->jb_surfaces, "surface_id", &sf); jb_int(ctx->jb_surfaces, sid);
    jb_key(ctx->jb_surfaces, "owner_feature_id", &sf); jb_int(ctx->jb_surfaces, owner_fid);
    jb_key(ctx->jb_surfaces, "name", &sf); jb_str(ctx->jb_surfaces, sname);
    jb_key(ctx->jb_surfaces, "area_mm2", &sf); jb_double(ctx->jb_surfaces, area * s * s);
    jb_key(ctx->jb_surfaces, "origin_mm", &sf); jb_vec3(ctx->jb_surfaces, origin_mm);
    jb_key(ctx->jb_surfaces, "center_mm", &sf); jb_vec3(ctx->jb_surfaces, center_mm);
    jb_key(ctx->jb_surfaces, "normal", &sf); jb_vec3(ctx->jb_surfaces, normal);
    jb_key(ctx->jb_surfaces, "e1", &sf); jb_vec3(ctx->jb_surfaces, e1);
    jb_key(ctx->jb_surfaces, "e2", &sf); jb_vec3(ctx->jb_surfaces, e2);
    jb_key(ctx->jb_surfaces, "bbox_min_mm", &sf); jb_vec3(ctx->jb_surfaces, bmin_mm);
    jb_key(ctx->jb_surfaces, "bbox_max_mm", &sf); jb_vec3(ctx->jb_surfaces, bmax_mm);
    jb_char(ctx->jb_surfaces, '}');
    return PRO_TK_NO_ERROR;
}

static void op_inspect_references(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 0);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target model is not loaded in the attached Creo session.");
        return;
    }

    int include_edges = 1;
    int max_surfaces = 200;
    int max_edges = 500;
    jobj_get_bool(req, "include_edges", &include_edges);
    jobj_get_int(req, "max_surfaces", &max_surfaces);
    jobj_get_int(req, "max_edges", &max_edges);
    if (max_surfaces < 1) max_surfaces = 1;
    if (max_surfaces > 2000) max_surfaces = 2000;
    if (max_edges < 0) max_edges = 0;
    if (max_edges > 5000) max_edges = 5000;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    double len_to_mm = 1.0;
    char unit_name[64] = {0};
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, unit_name, sizeof(unit_name));

    double vol_mm3 = 0.0, area_mm2 = 0.0;
    int has_solid = 0;
    read_solid_volume_mm3(solid, len_to_mm, &vol_mm3, &area_mm2, &has_solid);

    jbuf_t jb_feats, jb_planes, jb_axes, jb_csys, jb_surfs, jb_edges, jb_comps;
    jb_init(&jb_feats);
    jb_init(&jb_planes);
    jb_init(&jb_axes);
    jb_init(&jb_csys);
    jb_init(&jb_surfs);
    jb_init(&jb_edges);
    jb_init(&jb_comps);

    feat_inspect_ctx_t fctx = {
        solid, len_to_mm,
        &jb_feats, 1, 0,
        &jb_planes, 1, 0,
        mtype == PRO_MDL_ASSEMBLY ? &jb_comps : NULL, 1, 0
    };
    ProSolidFeatVisit(solid, inspect_feat_visit, NULL, &fctx);

    axis_inspect_ctx_t actx = {solid, len_to_mm, &jb_axes, 1, 0};
    ProSolidAxisVisit(solid, inspect_axis_visit, NULL, &actx);

    csys_inspect_ctx_t cctx = {solid, len_to_mm, &jb_csys, 1, 0};
    ProSolidCsysVisit(solid, inspect_csys_visit, NULL, &cctx);

    surf_edge_inspect_ctx_t sctx;
    memset(&sctx, 0, sizeof(sctx));
    sctx.solid = solid;
    sctx.len_to_mm = len_to_mm;
    sctx.max_surfaces = max_surfaces;
    sctx.include_edges = include_edges;
    sctx.max_edges = max_edges;
    sctx.jb_surfaces = &jb_surfs;
    sctx.first_surface = 1;
    sctx.jb_edges = &jb_edges;
    sctx.first_edge = 1;
    ProSolidSurfaceVisit(solid, inspect_surface_visit, NULL, &sctx);
    free(sctx.seen_edges.ids);

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    jb_key(&out, "model", &first); jb_str(&out, model_name);
    jb_key(&out, "model_type", &first); jb_str(&out, mtype == PRO_MDL_ASSEMBLY ? "assembly" : "part");
    jb_key(&out, "length_unit", &first); jb_str(&out, unit_name);
    jb_key(&out, "length_to_mm_scale", &first); jb_double(&out, len_to_mm);
    jb_key(&out, "has_solid", &first); jb_bool(&out, has_solid);
    jb_key(&out, "volume_mm3", &first); jb_double(&out, vol_mm3);
    jb_key(&out, "surface_area_mm2", &first); jb_double(&out, area_mm2);
    jb_key(&out, "feature_count", &first); jb_int(&out, fctx.feature_count);
    jb_key(&out, "total_solid_surfaces", &first); jb_int(&out, sctx.total_surfaces);
    jb_key(&out, "datum_planes", &first); jb_char(&out, '['); jb_raw(&out, jb_planes.data); jb_char(&out, ']');
    jb_key(&out, "datum_axes", &first); jb_char(&out, '['); jb_raw(&out, jb_axes.data); jb_char(&out, ']');
    jb_key(&out, "csys", &first); jb_char(&out, '['); jb_raw(&out, jb_csys.data); jb_char(&out, ']');
    jb_key(&out, "planar_surfaces", &first); jb_char(&out, '['); jb_raw(&out, jb_surfs.data); jb_char(&out, ']');
    jb_key(&out, "edges", &first); jb_char(&out, '['); jb_raw(&out, jb_edges.data); jb_char(&out, ']');
    jb_key(&out, "features", &first); jb_char(&out, '['); jb_raw(&out, jb_feats.data); jb_char(&out, ']');
    if (mtype == PRO_MDL_ASSEMBLY) {
        jb_key(&out, "components", &first); jb_char(&out, '['); jb_raw(&out, jb_comps.data); jb_char(&out, ']');
    }
    jb_char(&out, '}');
    emit_json_line(&out);

    jb_free(&out);
    jb_free(&jb_feats);
    jb_free(&jb_planes);
    jb_free(&jb_axes);
    jb_free(&jb_csys);
    jb_free(&jb_surfs);
    jb_free(&jb_edges);
    jb_free(&jb_comps);
}

/* ========================================================================= */
/*                     OP 2: datum_plane_offset                              */
/* ========================================================================= */

static void op_datum_plane_offset(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    double offset_mm = 0.0;
    if (!jobj_get_double(req, "offset_mm", &offset_mm)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Missing or invalid offset_mm.");
        return;
    }
    int flip = 0;
    jobj_get_bool(req, "flip", &flip);

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid datum plane feature name.");
            return;
        }
        has_name = 1;
    }

    ProModelitem ref_item;
    st = resolve_planar_ref(solid, jobj_get(req, "reference"), &ref_item);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve planar reference for offset datum plane.");
        return;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before creating datum plane.");
        return;
    }

    ProElement tree = NULL, constrs = NULL, constr = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_DATUM);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, feat_name_w);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_DTMPLN_CONSTRAINTS, &constrs);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(constrs, PRO_E_DTMPLN_CONSTRAINT, &constr);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(constr, PRO_E_DTMPLN_CONSTR_TYPE, PRO_DTMPLN_OFFS);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(constr, PRO_E_DTMPLN_CONSTR_REF, &ref_item);
    if (st == PRO_TK_NO_ERROR) st = elem_add_double(constr, PRO_E_DTMPLN_CONSTR_REF_OFFSET, offset_mm / len_to_mm);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(tree, PRO_E_DTMPLN_FLIP_DIR, flip ? PRO_DTMPLN_FLIP_DIR_YES : PRO_DTMPLN_FLIP_DIR_NO);
    }

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    }
    if (tree) ProElementFree(&tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("datum_plane_offset", st, 0, "Failed to create offset datum plane.", &errors, -1, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, 0, &receipt))
        return;

    ProModelitem new_surf;
    int new_surf_id = -1;
    if (get_feature_first_geom(&feat, PRO_SURFACE, &new_surf))
        new_surf_id = new_surf.id;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "surface_id", &first); jb_int(&out, new_surf_id);
    jb_key(&out, "offset_mm", &first); jb_double(&out, offset_mm);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                       OP 3: extrude_feature                               */
/* ========================================================================= */

typedef enum {
    SEC_RECTANGLE = 1,
    SEC_CIRCLE,
    SEC_POLYGON,
    SEC_POLYLINE
} section_kind_t;

typedef struct {
    section_kind_t kind;
    double cx, cy, radius;
    int n_pts;
    double pts[MAX_POLY_POINTS][2];
} parsed_section_t;

static int parse_point2(const jval_t *val, double out[2])
{
    if (!val || val->type != J_ARRAY || val->u.array.count != 2)
        return 0;
    return jval_as_double(val->u.array.items[0], &out[0]) &&
           jval_as_double(val->u.array.items[1], &out[1]);
}

static int parse_section_spec(const jval_t *sec, double len_to_mm, parsed_section_t *out, const char **err_msg)
{
    memset(out, 0, sizeof(*out));
    if (!sec || sec->type != J_OBJECT) {
        *err_msg = "Missing section object.";
        return 0;
    }
    const char *kind = NULL;
    if (!jobj_get_string(sec, "kind", &kind)) {
        *err_msg = "Missing section.kind.";
        return 0;
    }
    double inv = 1.0 / len_to_mm;

    if (strcmp(kind, "rectangle") == 0) {
        out->kind = SEC_RECTANGLE;
        double x1 = 0, y1 = 0, x2 = 0, y2 = 0;
        const jval_t *ca = jobj_get(sec, "corner_a_mm");
        const jval_t *cb = jobj_get(sec, "corner_b_mm");
        if (ca && cb) {
            double a[2], b[2];
            if (!parse_point2(ca, a) || !parse_point2(cb, b)) {
                *err_msg = "Invalid rectangle corner_a_mm / corner_b_mm.";
                return 0;
            }
            x1 = a[0]; y1 = a[1]; x2 = b[0]; y2 = b[1];
        } else {
            double w = 0, h = 0;
            if (!jobj_get_double(sec, "width_mm", &w) || !jobj_get_double(sec, "height_mm", &h) || w <= 0 || h <= 0) {
                *err_msg = "Rectangle requires corner_a_mm/corner_b_mm or positive width_mm/height_mm.";
                return 0;
            }
            double center[2] = {0.0, 0.0};
            const jval_t *cval = jobj_get(sec, "center_mm");
            if (cval && !parse_point2(cval, center)) {
                *err_msg = "Invalid rectangle center_mm.";
                return 0;
            }
            x1 = center[0] - 0.5 * w;
            y1 = center[1] - 0.5 * h;
            x2 = center[0] + 0.5 * w;
            y2 = center[1] + 0.5 * h;
        }
        if (fabs(x2 - x1) < 1e-6 || fabs(y2 - y1) < 1e-6) {
            *err_msg = "Rectangle must have nonzero width and height.";
            return 0;
        }
        double minx = (x1 < x2 ? x1 : x2) * inv;
        double maxx = (x1 < x2 ? x2 : x1) * inv;
        double miny = (y1 < y2 ? y1 : y2) * inv;
        double maxy = (y1 < y2 ? y2 : y1) * inv;
        out->n_pts = 4;
        out->pts[0][0] = minx; out->pts[0][1] = miny;
        out->pts[1][0] = maxx; out->pts[1][1] = miny;
        out->pts[2][0] = maxx; out->pts[2][1] = maxy;
        out->pts[3][0] = minx; out->pts[3][1] = maxy;
        return 1;
    }

    if (strcmp(kind, "circle") == 0) {
        out->kind = SEC_CIRCLE;
        double center[2] = {0.0, 0.0};
        const jval_t *cval = jobj_get(sec, "center_mm");
        if (cval && !parse_point2(cval, center)) {
            *err_msg = "Invalid circle center_mm.";
            return 0;
        }
        double rad = 0.0, diam = 0.0;
        if (jobj_get_double(sec, "radius_mm", &rad)) {
            if (rad <= 1e-6) {
                *err_msg = "Circle radius_mm must be positive.";
                return 0;
            }
        } else if (jobj_get_double(sec, "diameter_mm", &diam)) {
            if (diam <= 1e-6) {
                *err_msg = "Circle diameter_mm must be positive.";
                return 0;
            }
            rad = 0.5 * diam;
        } else {
            *err_msg = "Circle requires radius_mm or diameter_mm.";
            return 0;
        }
        out->cx = center[0] * inv;
        out->cy = center[1] * inv;
        out->radius = rad * inv;
        return 1;
    }

    if (strcmp(kind, "polygon") == 0 || strcmp(kind, "polyline") == 0) {
        int is_poly = (strcmp(kind, "polygon") == 0);
        out->kind = is_poly ? SEC_POLYGON : SEC_POLYLINE;
        int closed = 1;
        if (!is_poly)
            jobj_get_bool(sec, "closed", &closed);

        const jval_t *pts = jobj_get(sec, "points_mm");
        if (!pts || pts->type != J_ARRAY || pts->u.array.count < 3 || pts->u.array.count > MAX_POLY_POINTS) {
            *err_msg = "Polygon/polyline requires points_mm with at least 3 points.";
            return 0;
        }
        int n = (int)pts->u.array.count;
        for (int i = 0; i < n; ++i) {
            double p[2];
            if (!parse_point2(pts->u.array.items[i], p)) {
                *err_msg = "Invalid 2D coordinate in points_mm.";
                return 0;
            }
            out->pts[i][0] = p[0] * inv;
            out->pts[i][1] = p[1] * inv;
        }
        /* Check if last vertex duplicates the first */
        double close_dist = hypot(out->pts[n - 1][0] - out->pts[0][0],
                                  out->pts[n - 1][1] - out->pts[0][1]);
        if (close_dist < 1e-6) {
            --n;
        } else if (!closed) {
            *err_msg = "Solid extrude requires a closed polyline loop.";
            return 0;
        }
        if (n < 3) {
            *err_msg = "Closed polygon/polyline requires at least 3 distinct vertices.";
            return 0;
        }
        for (int i = 0; i < n; ++i) {
            int j = (i + 1) % n;
            double seg = hypot(out->pts[j][0] - out->pts[i][0], out->pts[j][1] - out->pts[i][1]);
            if (seg < 1e-6) {
                *err_msg = "Consecutive polygon/polyline vertices must be distinct.";
                return 0;
            }
        }
        /* Canonicalize closed loop to CCW (positive signed area) so Creo cut material side is deterministic */
        double signed_area2 = 0.0;
        for (int i = 0; i < n; ++i) {
            int j = (i + 1) % n;
            signed_area2 += out->pts[i][0] * out->pts[j][1] - out->pts[j][0] * out->pts[i][1];
        }
        if (signed_area2 < 0.0) {
            for (int i = 0; i < n / 2; ++i) {
                double tx = out->pts[i][0], ty = out->pts[i][1];
                out->pts[i][0] = out->pts[n - 1 - i][0];
                out->pts[i][1] = out->pts[n - 1 - i][1];
                out->pts[n - 1 - i][0] = tx;
                out->pts[n - 1 - i][1] = ty;
            }
        }
        out->n_pts = n;
        return 1;
    }

    *err_msg = "Unsupported section.kind. Use rectangle, circle, polygon, or polyline.";
    return 0;
}

static ProError add_entities_to_section(ProSection sec, const parsed_section_t *spec)
{
    if (spec->kind == SEC_CIRCLE) {
        Pro2dCircledef circ;
        memset(&circ, 0, sizeof(circ));
        circ.type = PRO_2D_CIRCLE;
        circ.center[0] = spec->cx;
        circ.center[1] = spec->cy;
        circ.radius = spec->radius;
        int ent_id = -1;
        return ProSectionEntityAdd(sec, (Pro2dEntdef *)&circ, &ent_id);
    }

    for (int i = 0; i < spec->n_pts; ++i) {
        int j = (i + 1) % spec->n_pts;
        Pro2dLinedef line;
        memset(&line, 0, sizeof(line));
        line.type = PRO_2D_LINE;
        line.end1[0] = spec->pts[i][0];
        line.end1[1] = spec->pts[i][1];
        line.end2[0] = spec->pts[j][0];
        line.end2[1] = spec->pts[j][1];
        int ent_id = -1;
        ProError st = ProSectionEntityAdd(sec, (Pro2dEntdef *)&line, &ent_id);
        if (st != PRO_TK_NO_ERROR)
            return st;
    }
    return PRO_TK_NO_ERROR;
}

static void format_sec_errors(ProWSecerror *sec_err, const char *step, ProError st, char *buf, size_t cap)
{
    int count = 0;
    if (sec_err && *sec_err)
        ProSecerrorCount(sec_err, &count);
    if (count > 0) {
        ProMsg wmsg = {0};
        char msg_utf8[512] = {0};
        if (ProSecerrorMsgGet(*sec_err, 0, wmsg) == PRO_TK_NO_ERROR)
            wide_to_utf8(wmsg, msg_utf8, sizeof(msg_utf8));
        snprintf(buf, cap, "Section %s failed (code=%d, sec_errors=%d): %s", step, (int)st, count, msg_utf8);
    } else {
        snprintf(buf, cap, "Section %s failed (code=%d).", step, (int)st);
    }
}

static ProError solve_and_validate_closed_section(
    ProSection sec,
    int is_standalone_probe,
    const double csys_pt[2],
    ProSectionShape *shape_out,
    char *diag_buf,
    size_t diag_cap
)
{
    if (diag_buf && diag_cap > 0)
        diag_buf[0] = '\0';

    ProWSecerror sec_err = NULL;
    ProError st = ProSecerrorAlloc(&sec_err);
    if (st != PRO_TK_NO_ERROR)
        return st;

    ProBoolean im_mode = PRO_B_FALSE;
    if (ProSectionIntentManagerModeGet(sec, &im_mode) == PRO_TK_NO_ERROR && im_mode == PRO_B_TRUE) {
        ProSectionIntentManagerModeSet(sec, PRO_B_FALSE);
    }

    double cx = csys_pt ? csys_pt[0] : 0.0;
    double cy = csys_pt ? csys_pt[1] : 0.0;

    /* Per ProSection.h: Solve -> Autodim -> Regenerate -> ShapeGet */
    st = ProSectionSolve(sec, &sec_err);
    if (st == PRO_TK_NO_ERROR) {
        ProSecerrorFree(&sec_err);
        ProSecerrorAlloc(&sec_err);
        st = ProSectionAutodim(sec, &sec_err);
    }

    if (st != PRO_TK_NO_ERROR) {
        /* Fallback 1: Rigid solve against a 2D coordinate system (preserves exact floating-point coordinates
           without Intent Manager rounding weak dimensions). */
        Pro2dCoordSysdef csys;
        memset(&csys, 0, sizeof(csys));
        csys.type = PRO_2D_COORD_SYS;
        csys.pnt[0] = cx;
        csys.pnt[1] = cy;
        int cid = -1;
        ProSectionEntityAdd(sec, (Pro2dEntdef *)&csys, &cid);
        ProSecerrorFree(&sec_err);
        ProSecerrorAlloc(&sec_err);
        st = ProSectionSolveRigid(sec, &sec_err);

        if (st != PRO_TK_NO_ERROR && !is_standalone_probe) {
            /* Fallback 2 (feature section): e.g. circle centered exactly on origin (0,0) coincident with CSYS.
               Remove temporary CSYS and let Intent Manager snap center to projected refs & resolve cleanly. */
            if (cid >= 0) {
                ProSectionEntityDelete(sec, cid);
            }
            if (ProSectionIntentManagerModeSet(sec, PRO_B_TRUE) == PRO_TK_NO_ERROR &&
                ProSectionIntentManagerModeSet(sec, PRO_B_FALSE) == PRO_TK_NO_ERROR) {
                st = PRO_TK_NO_ERROR;
            }
        }

        if (st != PRO_TK_NO_ERROR) {
            format_sec_errors(&sec_err, "ProSectionSolveRigid", st, diag_buf, diag_cap);
            ProSecerrorFree(&sec_err);
            return st;
        }
    }

    ProSecerrorFree(&sec_err);
    ProSecerrorAlloc(&sec_err);
    st = ProSectionRegenerate(sec, &sec_err);
    if (st != PRO_TK_NO_ERROR) {
        format_sec_errors(&sec_err, "ProSectionRegenerate", st, diag_buf, diag_cap);
        ProSecerrorFree(&sec_err);
        return st;
    }

    ProSectionShape shape = PRO_SECSHAPE_EMPTY;
    st = ProSectionShapeGet(sec, &shape);
    if (shape_out) *shape_out = shape;
    if (st != PRO_TK_NO_ERROR) {
        snprintf(diag_buf, diag_cap, "ProSectionShapeGet failed (code=%d).", (int)st);
    } else if (shape != PRO_SECSHAPE_1_CLOSED_LOOP && shape != PRO_SECSHAPE_MULTI_CLOSED_LOOPS) {
        snprintf(diag_buf, diag_cap, "Section is not a valid closed loop (ProSectionShape=%d).", (int)shape);
        st = PRO_TK_NOT_VALID;
    }

    ProSecerrorFree(&sec_err);
    return st;
}

static void pick_noncoincident_csys_pt(const parsed_section_t *spec, double out_pt[2])
{
    /* Place fallback CSYS away from circle center / vertices so ProSectionSolveRigid never creates a zero dimension */
    double min_x = 0.0, min_y = 0.0;
    if (spec->kind == SEC_CIRCLE) {
        min_x = spec->cx - spec->radius;
        min_y = spec->cy - spec->radius;
    } else if (spec->n_pts > 0) {
        min_x = spec->pts[0][0];
        min_y = spec->pts[0][1];
        for (int i = 1; i < spec->n_pts; ++i) {
            if (spec->pts[i][0] < min_x) min_x = spec->pts[i][0];
            if (spec->pts[i][1] < min_y) min_y = spec->pts[i][1];
        }
    }
    out_pt[0] = min_x - 17.3;
    out_pt[1] = min_y - 23.7;
}

/* Pre-validate 2D loop closure via standalone ProSection2DAlloc before touching the part */
static ProError prevalidate_section_2d(const parsed_section_t *spec, ProSectionShape *shape_out, char *diag, size_t diag_cap)
{
    ProSection probe = NULL;
    ProError st = ProSection2DAlloc(&probe);
    if (st != PRO_TK_NO_ERROR) {
        snprintf(diag, diag_cap, "ProSection2DAlloc failed (code=%d).", (int)st);
        return st;
    }
    st = add_entities_to_section(probe, spec);
    if (st != PRO_TK_NO_ERROR) {
        snprintf(diag, diag_cap, "ProSectionEntityAdd failed (code=%d).", (int)st);
    } else {
        double csys_pt[2];
        pick_noncoincident_csys_pt(spec, csys_pt);
        st = solve_and_validate_closed_section(probe, 1, csys_pt, shape_out, diag, diag_cap);
    }
    ProSectionFree(&probe);
    return st;
}

static ProError configure_extrude_body_and_depth(
    ProSolid solid,
    ProElement tree,
    int is_cut,
    int has_body_id,
    int body_id,
    int new_body,
    int depth_mode, /* 0=blind, 1=symmetric, 2=through_all */
    double depth_model,
    int reverse_dir
)
{
    ProError st = PRO_TK_NO_ERROR;

    /* Direction & Material Side (must be set after PRO_E_STD_SECTION is defined):
       For protrusion, SIDE_TWO grows along positive plane normal (+Z on FRONT);
       For cut, SIDE_ONE cuts along negative plane normal (into solid from an outward face). */
    int dir_val = is_cut
        ? (reverse_dir ? PRO_EXT_CR_IN_SIDE_TWO : PRO_EXT_CR_IN_SIDE_ONE)
        : (reverse_dir ? PRO_EXT_CR_IN_SIDE_ONE : PRO_EXT_CR_IN_SIDE_TWO);
    st = elem_set_or_add_int(tree, PRO_E_STD_DIRECTION, dir_val);
    if (st != PRO_TK_NO_ERROR) return st;

    if (is_cut) {
        /* For closed CCW loops, SIDE_TWO removes material INSIDE the loop (pocket/hole);
           SIDE_ONE removes material OUTSIDE the loop. */
        st = elem_set_or_add_int(tree, PRO_E_STD_MATRLSIDE, PRO_EXT_MATERIAL_SIDE_TWO);
        if (st != PRO_TK_NO_ERROR) return st;
    }

    /* Depth */
    ProElement ext_depth = NULL, depth_from = NULL, depth_to = NULL;
    st = elem_get_or_add_compound(tree, PRO_E_STD_EXT_DEPTH, &ext_depth);
    if (st != PRO_TK_NO_ERROR) return st;
    st = elem_get_or_add_compound(ext_depth, PRO_E_EXT_DEPTH_FROM, &depth_from);
    if (st != PRO_TK_NO_ERROR) return st;
    st = elem_get_or_add_compound(ext_depth, PRO_E_EXT_DEPTH_TO, &depth_to);
    if (st != PRO_TK_NO_ERROR) return st;

    st = elem_set_or_add_int(depth_from, PRO_E_EXT_DEPTH_FROM_TYPE, PRO_EXT_DEPTH_FROM_NONE);
    if (st != PRO_TK_NO_ERROR) return st;

    if (depth_mode == 0) {
        st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_TO_BLIND);
        if (st == PRO_TK_NO_ERROR)
            st = elem_set_or_add_double(depth_to, PRO_E_EXT_DEPTH_TO_VALUE, depth_model);
    } else if (depth_mode == 1) {
        st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_SYMMETRIC);
        if (st == PRO_TK_NO_ERROR)
            st = elem_set_or_add_double(depth_to, PRO_E_EXT_DEPTH_TO_VALUE, depth_model);
    } else {
        st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_TO_ALL);
    }
    if (st != PRO_TK_NO_ERROR) return st;

    /* Body options (Creo 7+ multibody) */
    ProElement body_elem = NULL;
    st = elem_get_or_add_compound(tree, PRO_E_BODY, &body_elem);
    if (st != PRO_TK_NO_ERROR) return st;
    elem_remove_if_present(body_elem, PRO_E_BODY_SELECT);

    if (is_cut) {
        if (has_body_id) {
            ProModelitem bitem;
            st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
            if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
            if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
        } else {
            st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_ALL);
        }
    } else {
        if (new_body) {
            st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
        } else if (has_body_id) {
            ProModelitem bitem;
            st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
            if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
            if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
        } else {
            ProSolidBody def_body;
            if (ProSolidDefaultBodyGet(solid, &def_body) == PRO_TK_NO_ERROR) {
                ProModelitem bitem;
                st = ProModelitemInit((ProMdl)solid, def_body.id, PRO_BODY, &bitem);
                if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
            } else {
                st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
            }
        }
    }
    return st;
}

static void op_extrude_feature(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    const char *mode_str = NULL;
    if (!jobj_get_string(req, "mode", &mode_str) ||
        (strcmp(mode_str, "protrusion") != 0 && strcmp(mode_str, "cut") != 0)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "extrude_feature requires mode = 'protrusion' or 'cut'.");
        return;
    }
    int is_cut = (strcmp(mode_str, "cut") == 0);

    const char *depth_type_str = "blind";
    jobj_get_string(req, "depth_type", &depth_type_str);
    int depth_mode = 0;
    if (strcmp(depth_type_str, "blind") == 0) depth_mode = 0;
    else if (strcmp(depth_type_str, "symmetric") == 0) depth_mode = 1;
    else if (strcmp(depth_type_str, "through_all") == 0) depth_mode = 2;
    else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "depth_type must be blind, symmetric, or through_all.");
        return;
    }

    double depth_mm = 0.0;
    if (depth_mode != 2) {
        if (!jobj_get_double(req, "depth_mm", &depth_mm) || depth_mm <= 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Positive depth_mm is required for blind/symmetric extrude.");
            return;
        }
    } else if (!is_cut) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "through_all depth_type is only supported for cut mode.");
        return;
    }

    int reverse_dir = 0;
    jobj_get_bool(req, "reverse_direction", &reverse_dir);

    int new_body = 0;
    jobj_get_bool(req, "new_body", &new_body);
    int body_id = -1;
    int has_body_id = jobj_get_int(req, "body_id", &body_id) && body_id >= 0;

    const char *view_dir_str = "side_one";
    jobj_get_string(req, "view_dir", &view_dir_str);
    ProSecViewDirType view_dir = PRO_SEC_VIEW_DIR_SIDE_ONE;
    if (strcmp(view_dir_str, "side_two") == 0)
        view_dir = PRO_SEC_VIEW_DIR_SIDE_TWO;

    const char *orient_dir_str = "right";
    jobj_get_string(req, "orient_dir", &orient_dir_str);
    ProSecOrientDirType orient_dir = PRO_SEC_ORIENT_DIR_RIGHT;
    if (strcmp(orient_dir_str, "left") == 0) orient_dir = PRO_SEC_ORIENT_DIR_LEFT;
    else if (strcmp(orient_dir_str, "up") == 0) orient_dir = PRO_SEC_ORIENT_DIR_UP;
    else if (strcmp(orient_dir_str, "down") == 0) orient_dir = PRO_SEC_ORIENT_DIR_DOWN;

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);

    parsed_section_t sec_spec;
    const char *sec_err = "Invalid section.";
    if (!parse_section_spec(jobj_get(req, "section"), len_to_mm, &sec_spec, &sec_err)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, sec_err);
        return;
    }

    ProModelitem sketch_plane;
    st = resolve_planar_ref(solid, jobj_get(req, "sketch_plane"), &sketch_plane);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve sketch_plane reference.");
        return;
    }

    ProModelitem orient_ref;
    ProModelitem second_perp;
    int has_second_perp = 0;
    const jval_t *orient_val = jobj_get(req, "orient_ref");
    if (orient_val && orient_val->type != J_NULL) {
        st = resolve_orient_ref(solid, orient_val, &orient_ref);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve orient_ref reference.");
            return;
        }
        has_second_perp = find_second_perp_plane(solid, &sketch_plane, &orient_ref, &second_perp);
    } else {
        if (!auto_select_orient_plane(solid, &sketch_plane, &orient_ref, &second_perp, &has_second_perp)) {
            emit_error("reference", PRO_TK_E_NOT_FOUND, 0,
                       "Could not auto-select a perpendicular orient_ref datum plane; supply orient_ref explicitly.");
            return;
        }
    }

    /* Validate 2D loop closure with ProSection2DAlloc before modifying solid */
    ProSectionShape pre_shape = PRO_SECSHAPE_EMPTY;
    char sec_diag[768] = {0};
    st = prevalidate_section_2d(&sec_spec, &pre_shape, sec_diag, sizeof(sec_diag));
    if (st != PRO_TK_NO_ERROR) {
        emit_error("section", st, 0, sec_diag[0] ? sec_diag : "2D section failed ProSection2DAlloc closure/solve validation.");
        return;
    }

    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before extrude.");
        return;
    }

    /* Step 1: Create incomplete extrude feature with sketch plane setup so Creo builds the sketch frame */
    ProElement init_tree = NULL, sec_elem = NULL, setup_plane = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &init_tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_TYPE, PRO_FEAT_PROTRUSION);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_EXT_SURF_CUT_SOLID_TYPE, PRO_EXT_FEAT_TYPE_SOLID);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(init_tree, PRO_E_REMOVE_MATERIAL,
                          is_cut ? PRO_EXT_MATERIAL_REMOVE : PRO_EXT_MATERIAL_ADD);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_FORM, PRO_EXTRUDE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEAT_FORM_IS_THIN, PRO_EXT_FEAT_FORM_NO_THIN);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(init_tree, PRO_E_STD_FEATURE_NAME, feat_name_w);

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(init_tree, PRO_E_STD_SECTION, &sec_elem);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(sec_elem, PRO_E_STD_SEC_SETUP_PLANE, &setup_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE, &sketch_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_VIEW_DIR, (int)view_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_DIR, (int)orient_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_REF, &orient_ref);

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, init_tree, PRO_FEAT_CR_INCOMPLETE_FEAT, &feat, &errors);
    }
    if (init_tree) ProElementFree(&init_tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("extrude_init", st, 0, "Failed to initialize extrude sketch setup.", &errors, -1, NULL, 0);
        return;
    }

    /* Step 2: Extract tree, populate PRO_E_SKETCHER, autodim & solve, set depth/direction/body, redefine */
    ProElement ext_tree = NULL;
    st = ProFeatureElemtreeExtract(&feat, NULL, PRO_FEAT_EXTRACT_NO_OPTS, &ext_tree);
    if (st != PRO_TK_NO_ERROR || !ext_tree) {
        delete_feature_silent(solid, feat.id);
        emit_error("extrude_extract", st, 0, "Failed to extract element tree for incomplete extrude.");
        return;
    }

    ProElement sketcher_elem = NULL;
    ProSection section = NULL;
    int allocated_section = 0;
    st = elem_get_by_path2(ext_tree, PRO_E_STD_SECTION, PRO_E_SKETCHER, &sketcher_elem);
    if (st == PRO_TK_NO_ERROR && sketcher_elem) {
        ProAppData ptr = NULL;
        if (ProElementSpecialvalueGet(sketcher_elem, NULL, &ptr) == PRO_TK_NO_ERROR && ptr) {
            section = (ProSection)ptr;
        }
    }
    if (!section) {
        st = ProSection2DAlloc(&section);
        if (st == PRO_TK_NO_ERROR) {
            allocated_section = 1;
            if (!sketcher_elem) {
                ProElement std_sec = NULL;
                st = elem_get_or_add_compound(ext_tree, PRO_E_STD_SECTION, &std_sec);
                if (st == PRO_TK_NO_ERROR) {
                    st = ProElementAlloc(PRO_E_SKETCHER, &sketcher_elem);
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
                        if (st == PRO_TK_NO_ERROR)
                            st = ProElemtreeElementAdd(std_sec, NULL, sketcher_elem);
                    }
                }
            } else {
                st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
            }
        }
    }

    /* Project orthogonal reference planes if the extracted section has < 2 references */
    if (st == PRO_TK_NO_ERROR && section) {
        ProIntlist existing_ids = NULL;
        int n_existing = 0;
        ProSectionEntityIdsGet(section, &existing_ids, &n_existing);
        if (existing_ids) ProArrayFree((ProArray *)&existing_ids);
        if (n_existing < 2) {
            ProSelection ref_sel = NULL;
            if (ProSelectionAlloc(NULL, &orient_ref, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
            if (has_second_perp && ProSelectionAlloc(NULL, &second_perp, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
        }
        int use_im_circle = (sec_spec.kind == SEC_CIRCLE &&
                             (fabs(sec_spec.cx) < 1e-4 || fabs(sec_spec.cy) < 1e-4));
        if (use_im_circle) {
            ProSectionIntentManagerModeSet(section, PRO_B_TRUE);
        }
        st = add_entities_to_section(section, &sec_spec);
        if (st == PRO_TK_NO_ERROR && use_im_circle) {
            st = ProSectionIntentManagerModeSet(section, PRO_B_FALSE);
            if (st == PRO_TK_NO_ERROR) {
                /* Enforce exact floating-point diameter/radius and offset in case Intent Manager rounded weak dims */
                ProIntlist dim_ids = NULL;
                int n_dims = 0;
                if (ProSecdimIdsGet(section, &dim_ids, &n_dims) == PRO_TK_NO_ERROR && dim_ids) {
                    for (int di = 0; di < n_dims; ++di) {
                        ProSecdimType dtype = PRO_TK_DIM_TYPE_UNKNOWN;
                        if (ProSecdimTypeGet(section, dim_ids[di], &dtype) == PRO_TK_NO_ERROR) {
                            if (dtype == PRO_TK_DIM_DIA) {
                                ProSecdimValueSet(section, dim_ids[di], 2.0 * sec_spec.radius);
                            } else if (dtype == PRO_TK_DIM_RAD) {
                                ProSecdimValueSet(section, dim_ids[di], sec_spec.radius);
                            } else if (dtype == PRO_TK_DIM_LINE_POINT) {
                                double cur_val = 0.0;
                                if (ProSecdimValueGet(section, dim_ids[di], &cur_val) == PRO_TK_NO_ERROR) {
                                    if (fabs(sec_spec.cx) >= 1e-4 && fabs(fabs(cur_val) - fabs(sec_spec.cx)) < 0.5)
                                        ProSecdimValueSet(section, dim_ids[di], fabs(sec_spec.cx));
                                    else if (fabs(sec_spec.cy) >= 1e-4 && fabs(fabs(cur_val) - fabs(sec_spec.cy)) < 0.5)
                                        ProSecdimValueSet(section, dim_ids[di], fabs(sec_spec.cy));
                                }
                            }
                        }
                    }
                    ProArrayFree((ProArray *)&dim_ids);
                }
                ProWSecerror im_err = NULL;
                if (ProSecerrorAlloc(&im_err) == PRO_TK_NO_ERROR) {
                    st = ProSectionRegenerate(section, &im_err);
                    if (st != PRO_TK_NO_ERROR)
                        format_sec_errors(&im_err, "ProSectionRegenerate(IM)", st, sec_diag, sizeof(sec_diag));
                    ProSecerrorFree(&im_err);
                }
            } else {
                snprintf(sec_diag, sizeof(sec_diag),
                         "Circle section Intent Manager conversion failed (code=%d).", (int)st);
            }
        }
    }

    ProSectionShape solved_shape = PRO_SECSHAPE_EMPTY;
    if (st == PRO_TK_NO_ERROR) {
        if (sec_spec.kind == SEC_CIRCLE && (fabs(sec_spec.cx) < 1e-4 || fabs(sec_spec.cy) < 1e-4)) {
            st = ProSectionShapeGet(section, &solved_shape);
            if (st != PRO_TK_NO_ERROR) {
                snprintf(sec_diag, sizeof(sec_diag), "ProSectionShapeGet failed (code=%d).", (int)st);
            } else if (solved_shape != PRO_SECSHAPE_1_CLOSED_LOOP &&
                       solved_shape != PRO_SECSHAPE_MULTI_CLOSED_LOOPS) {
                snprintf(sec_diag, sizeof(sec_diag), "Circle section is not closed (shape=%d).", (int)solved_shape);
                st = PRO_TK_NOT_VALID;
            }
        } else {
            const double origin_csys[2] = {0.0, 0.0};
            st = solve_and_validate_closed_section(section, 0, origin_csys, &solved_shape, sec_diag, sizeof(sec_diag));
        }
    }

    ProMatrix loc_mat;
    int has_loc = 0;
    if (st == PRO_TK_NO_ERROR && section && ProSectionLocationGet(section, loc_mat) == PRO_TK_NO_ERROR) {
        has_loc = 1;
    }

    if (st == PRO_TK_NO_ERROR) {
        st = configure_extrude_body_and_depth(
            solid, ext_tree, is_cut, has_body_id, body_id, new_body,
            depth_mode, depth_mm / len_to_mm, reverse_dir
        );
    }

    memset(&errors, 0, sizeof(errors));
    if (st == PRO_TK_NO_ERROR) {
        st = redefine_feature_with_opts(&feat, ext_tree, PRO_FEAT_CR_NO_OPTS, &errors);
    }

    if (allocated_section && section)
        ProSectionFree(&section);
    ProFeatureElemtreeFree(&feat, ext_tree);

    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, feat.id);
        emit_error_ex("extrude_create", st, 0,
                      sec_diag[0] ? sec_diag : "Failed to complete extrude feature.",
                      &errors, -1, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, !is_cut, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "mode", &first); jb_str(&out, mode_str);
    jb_key(&out, "depth_type", &first); jb_str(&out, depth_type_str);
    if (depth_mode != 2) {
        jb_key(&out, "depth_mm", &first); jb_double(&out, depth_mm);
    }
    if (has_loc) {
        double sk_origin_mm[3] = {
            loc_mat[3][0] * len_to_mm,
            loc_mat[3][1] * len_to_mm,
            loc_mat[3][2] * len_to_mm
        };
        double sk_x[3] = {loc_mat[0][0], loc_mat[0][1], loc_mat[0][2]};
        double sk_y[3] = {loc_mat[1][0], loc_mat[1][1], loc_mat[1][2]};
        double sk_z[3] = {loc_mat[2][0], loc_mat[2][1], loc_mat[2][2]};
        jb_key(&out, "sketch_origin_mm", &first); jb_vec3(&out, sk_origin_mm);
        jb_key(&out, "sketch_x_axis", &first); jb_vec3(&out, sk_x);
        jb_key(&out, "sketch_y_axis", &first); jb_vec3(&out, sk_y);
        jb_key(&out, "sketch_normal", &first); jb_vec3(&out, sk_z);
    }
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                      OP 4: pattern_feature                                */
/* ========================================================================= */

static ProError add_direction_compound(ProElement parent, ProElemId dir_id, const ProModelitem *dir_ref)
{
    ProElement dir_elem = NULL, dir_comp = NULL;
    ProError st = elem_add_compound(parent, dir_id, &dir_elem);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(dir_elem, PRO_E_DIRECTION_COMPOUND, &dir_comp);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(dir_comp, PRO_E_DIRECTION_REFERENCE, dir_ref);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(dir_comp, PRO_E_DIRECTION_FLIP, 0);
    return st;
}

static void op_pattern_feature(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    int leader_id = -1;
    if (!jobj_get_int(req, "feature_id", &leader_id) || leader_id < 0) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "pattern_feature requires a valid feature_id.");
        return;
    }
    ProFeature leader;
    st = ProFeatureInit(solid, leader_id, &leader);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Leader feature_id not found in target part.");
        return;
    }

    const char *pat_type_str = NULL;
    if (!jobj_get_string(req, "pattern_type", &pat_type_str) ||
        (strcmp(pat_type_str, "direction") != 0 && strcmp(pat_type_str, "axis") != 0)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "pattern_type must be 'direction' or 'axis'.");
        return;
    }
    int is_dir = (strcmp(pat_type_str, "direction") == 0);

    const char *regen_str = "general";
    jobj_get_string(req, "regen_method", &regen_str);
    ProPatternRegMethod regen_method = PRO_PAT_GENERAL;
    if (strcmp(regen_str, "identical") == 0) regen_method = PRO_PAT_IDENTICAL;
    else if (strcmp(regen_str, "varying") == 0) regen_method = PRO_PAT_VARYING;

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid pattern feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before creating pattern.");
        return;
    }

    ProElement root = NULL;
    st = ProElementAlloc(PRO_E_PATTERN_ROOT, &root);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(root, PRO_E_GENPAT_TYPE, is_dir ? PRO_GENPAT_DIR_DRIVEN : PRO_GENPAT_AXIS_DRIVEN);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(root, PRO_E_GENPAT_REGEN_METHOD, (int)regen_method);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(root, PRO_E_STD_FEATURE_NAME, feat_name_w);

    int expected_instances = 1;

    if (st == PRO_TK_NO_ERROR && is_dir) {
        const jval_t *d1 = jobj_get(req, "direction1");
        if (!d1 || d1->type != J_OBJECT) {
            ProElementFree(&root);
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "direction pattern requires direction1.");
            return;
        }
        double spacing1_mm = 0.0;
        int count1 = 0, flip1 = 0;
        if (!jobj_get_double(d1, "spacing_mm", &spacing1_mm) || spacing1_mm <= 1e-6 ||
            !jobj_get_int(d1, "count", &count1) || count1 < 2) {
            ProElementFree(&root);
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "direction1 requires spacing_mm > 0 and count >= 2.");
            return;
        }
        jobj_get_bool(d1, "flip", &flip1);

        ProModelitem dir1_ref;
        st = resolve_direction_ref(solid, jobj_get(d1, "reference"), &dir1_ref);
        if (st != PRO_TK_NO_ERROR) {
            ProElementFree(&root);
            emit_error("reference", st, 0, "Could not resolve direction1.reference.");
            return;
        }

        ProElement pat_dir = NULL;
        st = elem_add_compound(root, PRO_E_GENPAT_DIR, &pat_dir);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_DIR_PAT_DIR1_OPT, PRO_GENPAT_TRANSLATIONAL);
        if (st == PRO_TK_NO_ERROR) st = add_direction_compound(pat_dir, PRO_E_GENPAT_DIR1, &dir1_ref);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_DIR_PAT_DIR1_FLIP, flip1 ? 1 : 0);
        if (st == PRO_TK_NO_ERROR) st = elem_add_double(pat_dir, PRO_E_GENPAT_DIR1_INC, spacing1_mm / len_to_mm);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_GENPAT_DIM_FIRST_DIR_NUM_INST, count1);
        expected_instances = count1;

        const jval_t *d2 = jobj_get(req, "direction2");
        if (st == PRO_TK_NO_ERROR && d2 && d2->type != J_NULL) {
            double spacing2_mm = 0.0;
            int count2 = 0, flip2 = 0;
            if (d2->type != J_OBJECT ||
                !jobj_get_double(d2, "spacing_mm", &spacing2_mm) || spacing2_mm <= 1e-6 ||
                !jobj_get_int(d2, "count", &count2) || count2 < 2) {
                ProElementFree(&root);
                emit_error("input", PRO_TK_BAD_INPUTS, 0, "direction2 requires spacing_mm > 0 and count >= 2.");
                return;
            }
            jobj_get_bool(d2, "flip", &flip2);

            ProModelitem dir2_ref;
            st = resolve_direction_ref(solid, jobj_get(d2, "reference"), &dir2_ref);
            if (st != PRO_TK_NO_ERROR) {
                ProElementFree(&root);
                emit_error("reference", st, 0, "Could not resolve direction2.reference.");
                return;
            }
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_DIR_PAT_DIR2_OPT, PRO_GENPAT_TRANSLATIONAL);
            if (st == PRO_TK_NO_ERROR) st = add_direction_compound(pat_dir, PRO_E_GENPAT_DIR2, &dir2_ref);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_DIR_PAT_DIR2_FLIP, flip2 ? 1 : 0);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(pat_dir, PRO_E_GENPAT_DIR2_INC, spacing2_mm / len_to_mm);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_dir, PRO_E_GENPAT_DIM_SECOND_DIR_NUM_INST, count2);
            expected_instances = count1 * count2;
        }
    } else if (st == PRO_TK_NO_ERROR) {
        /* Axis pattern */
        int count = 0, flip = 0;
        double angle_deg = 0.0;
        if (!jobj_get_int(req, "count", &count) || count < 2 ||
            !jobj_get_double(req, "angle_deg", &angle_deg) || fabs(angle_deg) < 1e-6 || fabs(angle_deg) > 360.0) {
            ProElementFree(&root);
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis pattern requires count >= 2 and nonzero angle_deg <= 360.");
            return;
        }
        jobj_get_bool(req, "flip", &flip);
        int total_mode = 0;
        jobj_get_bool(req, "total_angle_mode", &total_mode);
        double inc_deg = angle_deg;
        if (total_mode) {
            inc_deg = (fabs(fabs(angle_deg) - 360.0) < 1e-6) ? (angle_deg / (double)count)
                                                              : (angle_deg / (double)(count - 1));
        }

        ProModelitem axis_item;
        st = resolve_axis_ref(solid, jobj_get(req, "axis"), &axis_item);
        if (st != PRO_TK_NO_ERROR) {
            ProElementFree(&root);
            emit_error("reference", st, 0, "Could not resolve axis reference for axis pattern.");
            return;
        }

        ProElement pat_axis = NULL;
        st = elem_add_compound(root, PRO_E_GENPAT_AXIS, &pat_axis);
        if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(pat_axis, PRO_E_GENPAT_AXIS_REF, &axis_item);
        if (st == PRO_TK_NO_ERROR) st = elem_add_double(pat_axis, PRO_E_GENPAT_AXIS1_INC, inc_deg);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_axis, PRO_E_AXIS_PAT_DIR1_FLIP, flip ? 1 : 0);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_axis, PRO_E_GENPAT_DIM_FIRST_DIR_NUM_INST, count);
        expected_instances = count;

        const jval_t *radial = jobj_get(req, "radial");
        if (st == PRO_TK_NO_ERROR && radial && radial->type != J_NULL) {
            double r_spacing = 0.0;
            int r_count = 0, r_flip = 0;
            if (radial->type != J_OBJECT ||
                !jobj_get_double(radial, "spacing_mm", &r_spacing) || r_spacing <= 1e-6 ||
                !jobj_get_int(radial, "count", &r_count) || r_count < 2) {
                ProElementFree(&root);
                emit_error("input", PRO_TK_BAD_INPUTS, 0, "radial requires spacing_mm > 0 and count >= 2.");
                return;
            }
            jobj_get_bool(radial, "flip", &r_flip);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(pat_axis, PRO_E_GENPAT_AXIS2_INC, r_spacing / len_to_mm);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_axis, PRO_E_AXIS_PAT_DIR2_FLIP, r_flip ? 1 : 0);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(pat_axis, PRO_E_GENPAT_DIM_SECOND_DIR_NUM_INST, r_count);
            expected_instances = count * r_count;
        }
    }

    if (st == PRO_TK_NO_ERROR) {
        st = ProPatternCreate(&leader, PRO_FEAT_PATTERN, root);
    }
    if (root) ProElementFree(&root);

    if (st != PRO_TK_NO_ERROR) {
        emit_error("pattern_create", st, 0, "ProPatternCreate failed.");
        return;
    }

    /* Regenerate and read back pattern header + members */
    ProError regen_st = ProSolidRegenerate(solid, PRO_REGEN_NO_RESOLVE_MODE);
    if (regen_st != PRO_TK_NO_ERROR) {
        emit_error("regenerate", regen_st, 1, "ProSolidRegenerate failed after creating pattern.");
        return;
    }

    ProPatternStatus pstatus = PRO_PATTERN_NONE;
    ProPattern pattern;
    ProFeature header_feat;
    memset(&header_feat, 0, sizeof(header_feat));
    st = ProFeaturePatternStatusGet(&leader, &pstatus);
    if (st == PRO_TK_NO_ERROR && pstatus != PRO_PATTERN_LEADER)
        st = PRO_TK_GENERAL_ERROR;
    if (st == PRO_TK_NO_ERROR)
        st = ProFeaturePatternGet(&leader, PRO_FEAT_PATTERN, &pattern);
    if (st == PRO_TK_NO_ERROR)
        st = ProPatternHeaderGet(&pattern, &header_feat);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("readback", st, 1, "Could not verify created pattern header in model tree.");
        return;
    }

    ProFeature *members = NULL;
    int member_count = 0;
    st = ProPatternMembersGet(&pattern, &members);
    if (st == PRO_TK_NO_ERROR && members)
        st = ProArraySizeGet((ProArray)members, &member_count);
    if (st != PRO_TK_NO_ERROR || member_count < expected_instances) {
        if (members) ProArrayFree((ProArray *)&members);
        emit_error("readback", st == PRO_TK_NO_ERROR ? PRO_TK_GENERAL_ERROR : st, 1,
                   "Pattern member count did not match expected instance count.");
        return;
    }

    /* Verify every pattern member is active and healthy */
    unsigned int bad_mask = PRO_FEAT_STAT_FAILED | PRO_FEAT_STAT_CHILD_OF_FAILED |
                            PRO_FEAT_STAT_CHILD_OF_EXT_FAILED | PRO_FEAT_STAT_UNREGENERATED;
    for (int i = 0; i < member_count; ++i) {
        ProFeatStatus mst = PRO_FEAT_INVALID;
        unsigned int mflags = 0;
        ProFeatureStatusGet(&members[i], &mst);
        ProFeatureStatusflagsGet(&members[i], &mflags);
        if (mst != PRO_FEAT_ACTIVE || (mflags & bad_mask) != 0) {
            int bad_id = members[i].id;
            ProArrayFree((ProArray *)&members);
            emit_error_ex("feature_failed", PRO_TK_GENERAL_ERROR, 1,
                          "One or more pattern members failed regeneration.",
                          NULL, bad_id, feat_status_name(mst), mflags);
            return;
        }
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &header_feat, len_to_mm, vol_before, 0, &receipt)) {
        ProArrayFree((ProArray *)&members);
        return;
    }

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "pattern_type", &first); jb_str(&out, pat_type_str);
    jb_key(&out, "leader_feature_id", &first); jb_int(&out, leader.id);
    jb_key(&out, "member_count", &first); jb_int(&out, member_count);
    jb_key(&out, "member_feature_ids", &first);
    jb_char(&out, '[');
    for (int i = 0; i < member_count; ++i) {
        if (i > 0) jb_char(&out, ',');
        jb_int(&out, members[i].id);
    }
    jb_char(&out, ']');
    jb_char(&out, '}');
    emit_json_line(&out);

    ProArrayFree((ProArray *)&members);
    jb_free(&out);
}

/* ========================================================================= */
/*                   OP 5: edge_round & edge_chamfer                         */
/* ========================================================================= */

static ProError build_edge_collection(ProSolid solid, const int *edge_ids, int count, ProCollection *coll_out)
{
    ProCollection coll = NULL;
    ProCrvcollinstr instr = NULL;
    ProError st = ProCrvcollectionAlloc(&coll);
    if (st == PRO_TK_NO_ERROR) st = ProCrvcollinstrAlloc(PRO_CURVCOLL_ADD_ONE_INSTR, &instr);
    for (int i = 0; st == PRO_TK_NO_ERROR && i < count; ++i) {
        ProModelitem item;
        ProSelection sel = NULL;
        ProReference ref = NULL;
        st = ProModelitemInit((ProMdl)solid, edge_ids[i], PRO_EDGE, &item);
        if (st == PRO_TK_NO_ERROR) st = ProSelectionAlloc(NULL, &item, &sel);
        if (st == PRO_TK_NO_ERROR) st = ProSelectionToReference(sel, &ref);
        if (st == PRO_TK_NO_ERROR) st = ProCrvcollinstrReferenceAdd(instr, ref);
        if (ref) ProReferenceFree(ref);
        if (sel) ProSelectionFree(&sel);
    }
    if (st == PRO_TK_NO_ERROR) st = ProCrvcollectionInstructionAdd(coll, instr);
    if (instr) ProCrvcollinstrFree(instr);
    if (st != PRO_TK_NO_ERROR && coll) {
        ProCollectionFree(&coll);
        coll = NULL;
    }
    *coll_out = coll;
    return st;
}

static int parse_edge_id_list(const jval_t *req, int *ids_out, int *count_out)
{
    const jval_t *arr = jobj_get(req, "edge_ids");
    if (!arr || arr->type != J_ARRAY || arr->u.array.count == 0 || arr->u.array.count > MAX_ROUND_EDGES)
        return 0;
    int n = (int)arr->u.array.count;
    for (int i = 0; i < n; ++i) {
        int id = -1;
        if (!jval_as_int(arr->u.array.items[i], &id) || id < 0)
            return 0;
        for (int j = 0; j < i; ++j) {
            if (ids_out[j] == id)
                return 0;
        }
        ids_out[i] = id;
    }
    *count_out = n;
    return 1;
}

static void op_edge_round(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    int edge_ids[MAX_ROUND_EDGES];
    int edge_count = 0;
    if (!parse_edge_id_list(req, edge_ids, &edge_count)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "edge_round requires a non-empty list of unique edge_ids.");
        return;
    }
    double radius_mm = 0.0;
    if (!jobj_get_double(req, "radius_mm", &radius_mm) || radius_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "edge_round requires radius_mm > 0.");
        return;
    }
    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid round feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before edge_round.");
        return;
    }

    ProCollection coll = NULL;
    st = build_edge_collection(solid, edge_ids, edge_count, &coll);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve one or more edge_ids.");
        return;
    }

    ProElement tree = NULL, sets = NULL, set = NULL, conic = NULL, refs = NULL,
               crv_elem = NULL, spine = NULL, radii = NULL, rad = NULL, leg1 = NULL, trans = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_ROUND);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, feat_name_w);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_RNDCH_SETS, &sets);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(sets, PRO_E_RNDCH_SET, &set);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(set, PRO_E_RNDCH_SHAPE_OPTIONS, PRO_ROUND_TYPE_CONSTANT);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_COMPOUND_CONIC, &conic);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(conic, PRO_E_RNDCH_CONIC_TYPE, PRO_ROUND_CONIC_DISABLE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_REFERENCES, &refs);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(refs, PRO_E_RNDCH_REFERENCE_TYPE, PRO_ROUND_REF_EDGE);
    if (st == PRO_TK_NO_ERROR) {
        st = ProElementAlloc(PRO_E_STD_CURVE_COLLECTION_APPL, &crv_elem);
        if (st == PRO_TK_NO_ERROR) st = ProElementCollectionSet(crv_elem, coll);
        if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(refs, NULL, crv_elem);
        if (st != PRO_TK_NO_ERROR && crv_elem) ProElementFree(&crv_elem);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_COMPOUND_SPINE, &spine);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(spine, PRO_E_RNDCH_BALL_SPINE, PRO_ROUND_ROLLING_BALL);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(set, PRO_E_RNDCH_AUTO_CONTINUE, PRO_ROUND_AUTO_CONT_DISABLE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_RADII, &radii);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(radii, PRO_E_RNDCH_RADIUS, &rad);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(rad, PRO_E_RNDCH_LEG1, &leg1);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(leg1, PRO_E_RNDCH_LEG_TYPE, PRO_ROUND_RADIUS_TYPE_VALUE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_double(leg1, PRO_E_RNDCH_LEG_VALUE, radius_mm / len_to_mm);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_RNDCH_ATTACH_TYPE, PRO_ROUND_ATTACHED);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_RNDCH_TRANSITIONS, &trans);

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    }
    if (tree) ProElementFree(&tree);
    if (coll) ProCollectionFree(&coll);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("edge_round", st, 0, "Failed to create edge round feature.", &errors, -1, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, 1, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "radius_mm", &first); jb_double(&out, radius_mm);
    jb_key(&out, "edge_count", &first); jb_int(&out, edge_count);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

static void op_edge_chamfer(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    int edge_ids[MAX_ROUND_EDGES];
    int edge_count = 0;
    if (!parse_edge_id_list(req, edge_ids, &edge_count)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "edge_chamfer requires a non-empty list of unique edge_ids.");
        return;
    }
    double distance_mm = 0.0;
    if (!jobj_get_double(req, "distance_mm", &distance_mm) || distance_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "edge_chamfer requires distance_mm > 0.");
        return;
    }
    const char *schema_str = "d_x_d";
    jobj_get_string(req, "schema", &schema_str);
    ProChmSchema chm_schema = PRO_CHM_D_X_D;
    if (strcmp(schema_str, "45_x_d") == 0)
        chm_schema = PRO_CHM_45_X_D;
    else if (strcmp(schema_str, "d_x_d") != 0) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "edge_chamfer schema must be 'd_x_d' or '45_x_d'.");
        return;
    }

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid chamfer feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before edge_chamfer.");
        return;
    }

    ProCollection coll = NULL;
    st = build_edge_collection(solid, edge_ids, edge_count, &coll);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve one or more edge_ids.");
        return;
    }

    ProElement tree = NULL, sets = NULL, set = NULL, refs = NULL,
               crv_elem = NULL, radii = NULL, rad = NULL, leg1 = NULL, trans = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_CHAMFER);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, feat_name_w);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_RNDCH_SETS, &sets);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(sets, PRO_E_RNDCH_SET, &set);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(set, PRO_E_RNDCH_DIMENSIONAL_SCHEMA, (int)chm_schema);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(set, PRO_E_RNDCH_CHAMFER_SHAPE, PRO_CHM_TANGENT_LEGS);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_REFERENCES, &refs);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(refs, PRO_E_RNDCH_REFERENCE_TYPE, PRO_ROUND_REF_EDGE);
    if (st == PRO_TK_NO_ERROR) {
        st = ProElementAlloc(PRO_E_STD_CURVE_COLLECTION_APPL, &crv_elem);
        if (st == PRO_TK_NO_ERROR) st = ProElementCollectionSet(crv_elem, coll);
        if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(refs, NULL, crv_elem);
        if (st != PRO_TK_NO_ERROR && crv_elem) ProElementFree(&crv_elem);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(set, PRO_E_RNDCH_RADII, &radii);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(radii, PRO_E_RNDCH_RADIUS, &rad);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(rad, PRO_E_RNDCH_LEG1, &leg1);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(leg1, PRO_E_RNDCH_LEG_TYPE, PRO_ROUND_RADIUS_TYPE_VALUE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_double(leg1, PRO_E_RNDCH_LEG_VALUE, distance_mm / len_to_mm);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_RNDCH_ATTACH_TYPE, PRO_ROUND_ATTACHED);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_RNDCH_TRANSITIONS, &trans);

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    }
    if (tree) ProElementFree(&tree);
    if (coll) ProCollectionFree(&coll);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("edge_chamfer", st, 0, "Failed to create edge chamfer feature.", &errors, -1, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, 1, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "distance_mm", &first); jb_double(&out, distance_mm);
    jb_key(&out, "schema", &first); jb_str(&out, schema_str);
    jb_key(&out, "edge_count", &first); jb_int(&out, edge_count);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*              Utility Ops: part_create & part_save                         */
/* ========================================================================= */

static ProError create_default_datum_plane(ProSolid solid, ProDtmplnConstrType def_type, const wchar_t *name)
{
    ProElement tree = NULL, constrs = NULL, constr = NULL;
    ProError st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_DATUM);
    if (st == PRO_TK_NO_ERROR && name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, name);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_DTMPLN_CONSTRAINTS, &constrs);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(constrs, PRO_E_DTMPLN_CONSTRAINT, &constr);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(constr, PRO_E_DTMPLN_CONSTR_TYPE, (int)def_type);

    ProFeature feat;
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR)
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    if (tree) ProElementFree(&tree);
    return st;
}

static void switch_part_to_mmns(ProMdl mdl)
{
    ProUnitsystem *systems = NULL;
    if (ProMdlUnitsystemsCollect(mdl, &systems) != PRO_TK_NO_ERROR || !systems)
        return;
    int count = 0;
    if (ProArraySizeGet((ProArray)systems, &count) == PRO_TK_NO_ERROR) {
        int chosen = -1;
        for (int i = 0; i < count; ++i) {
            ProUnititem lunit;
            if (ProUnitsystemUnitGet(&systems[i], PRO_UNITTYPE_LENGTH, &lunit) == PRO_TK_NO_ERROR) {
                ProName uname = {0};
                if (ProUnitNameGet(&lunit, uname) == PRO_TK_NO_ERROR && _wcsicmp(uname, L"mm") == 0) {
                    chosen = i;
                    /* Prefer standard mmns */
                    if (wcsstr(systems[i].name, L"mmNs") || wcsstr(systems[i].name, L"mmns") ||
                        wcsstr(systems[i].name, L"millimeter Newton")) {
                        break;
                    }
                }
            }
        }
        if (chosen >= 0) {
            ProMdlPrincipalunitsystemSet(mdl, &systems[chosen], PRO_UNITCONVERT_SAME_DIMS,
                                         PRO_B_TRUE, PRO_VALUE_UNUSED);
        }
    }
    ProArrayFree((ProArray *)&systems);
}

static ProError create_default_csys_from_planes(
    ProSolid solid,
    const ProModelitem *p1,
    const ProModelitem *p2,
    const ProModelitem *p3,
    const wchar_t *name
)
{
    ProElement tree = NULL, constrs = NULL, c1 = NULL, c2 = NULL, c3 = NULL;
    ProError st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_CSYS);
    if (st == PRO_TK_NO_ERROR && name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, name);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_CSYS_ORIGIN_CONSTRS, &constrs);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(constrs, PRO_E_CSYS_ORIGIN_CONSTR, &c1);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(c1, PRO_E_CSYS_ORIGIN_CONSTR_REF, p1);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(constrs, PRO_E_CSYS_ORIGIN_CONSTR, &c2);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(c2, PRO_E_CSYS_ORIGIN_CONSTR_REF, p2);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(constrs, PRO_E_CSYS_ORIGIN_CONSTR, &c3);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(c3, PRO_E_CSYS_ORIGIN_CONSTR_REF, p3);

    ProFeature feat;
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR)
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    if (tree) ProElementFree(&tree);
    return st;
}

static void op_part_create(const jval_t *req)
{
    const char *name_utf8 = NULL;
    if (!jobj_get_string(req, "name", &name_utf8)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "part_create requires name.");
        return;
    }
    ProMdlName stem;
    ProMdlType mtype = PRO_MDL_PART;
    if (!parse_model_spec(name_utf8, stem, &mtype) || mtype != PRO_MDL_PART || wcslen(stem) > 31) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid part name (1-31 alphanumeric/_/- characters).");
        return;
    }

    int display = 1;
    int create_datums = 1;
    jobj_get_bool(req, "display", &display);
    jobj_get_bool(req, "create_default_datums", &create_datums);
    const char *units = "mmns";
    jobj_get_string(req, "units", &units);

    ProSolid part = NULL;
    ProError st = ProSolidMdlnameCreate(stem, PRO_MDLFILE_PART, &part);
    if (st != PRO_TK_NO_ERROR || !part) {
        emit_error("part_create", st, 0, "ProSolidMdlnameCreate failed (model may already exist in session).");
        return;
    }

    if (_stricmp(units, "mmns") == 0 || _stricmp(units, "mm") == 0)
        switch_part_to_mmns((ProMdl)part);

    if (create_datums) {
        ProModelitem p_right, p_top, p_front;
        if (!find_datum_plane_by_name(part, "RIGHT", &p_right))
            create_default_datum_plane(part, PRO_DTMPLN_DEF_X, L"RIGHT");
        if (!find_datum_plane_by_name(part, "TOP", &p_top))
            create_default_datum_plane(part, PRO_DTMPLN_DEF_Y, L"TOP");
        if (!find_datum_plane_by_name(part, "FRONT", &p_front))
            create_default_datum_plane(part, PRO_DTMPLN_DEF_Z, L"FRONT");

        if (find_datum_plane_by_name(part, "RIGHT", &p_right) &&
            find_datum_plane_by_name(part, "TOP", &p_top) &&
            find_datum_plane_by_name(part, "FRONT", &p_front)) {
            first_csys_ctx_t cctx;
            memset(&cctx, 0, sizeof(cctx));
            cctx.solid = part;
            ProSolidCsysVisit(part, find_first_csys_visit, NULL, &cctx);
            if (!cctx.found) {
                create_default_csys_from_planes(part, &p_right, &p_top, &p_front, L"PRT_CSYS_DEF");
            }
        }
    }

    ProSolidRegenerate(part, PRO_REGEN_NO_RESOLVE_MODE);

    if (display) {
        ProMdlDisplay((ProMdl)part);
    }

    double len_to_mm = 1.0;
    char unit_name[64] = {0};
    get_length_unit_to_mm((ProMdl)part, &len_to_mm, unit_name, sizeof(unit_name));

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)part, PRO_MDL_PART, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    jb_key(&out, "model", &first); jb_str(&out, model_name);
    jb_key(&out, "length_unit", &first); jb_str(&out, unit_name);
    jb_key(&out, "length_to_mm_scale", &first); jb_double(&out, len_to_mm);
    jb_key(&out, "created", &first); jb_bool(&out, 1);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

static void op_part_save(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 0);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target model is not loaded in the attached Creo session.");
        return;
    }

    const char *dir_utf8 = NULL;
    if (jobj_get_string(req, "directory", &dir_utf8) && *dir_utf8) {
        ProPath wdir = {0};
        if (!utf8_to_wide(dir_utf8, wdir, PRO_PATH_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid directory path.");
            return;
        }
        st = ProMdlnameBackup((ProMdl)solid, wdir);
    } else {
        st = ProMdlSave((ProMdl)solid);
    }

    if (st != PRO_TK_NO_ERROR) {
        emit_error("save", st, 0, "Failed to save/backup model.");
        return;
    }

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    jb_key(&out, "model", &first); jb_str(&out, model_name);
    jb_key(&out, "saved", &first); jb_bool(&out, 1);
    if (dir_utf8 && *dir_utf8) {
        jb_key(&out, "directory", &first); jb_str(&out, dir_utf8);
    }
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                    P1 OP 7: revolve_feature                               */
/* ========================================================================= */

static ProError elem_set_or_add_item_ref(ProElement parent, ProElemId id, ProModelitem *item)
{
    elem_remove_if_present(parent, id);
    return elem_add_item_ref(parent, id, item);
}

static ProError elem_add_sel(ProElement parent, ProElemId id, ProSelection sel)
{
    ProElement elem = NULL;
    ProError st = ProElementAlloc(id, &elem);
    if (st != PRO_TK_NO_ERROR)
        return st;
    ProReference ref = NULL;
    st = ProSelectionToReference(sel, &ref);
    if (st == PRO_TK_NO_ERROR) {
        st = ProElementReferenceSet(elem, ref);
        ProReferenceFree(ref);
    }
    if (st == PRO_TK_NO_ERROR)
        st = ProElemtreeElementAdd(parent, NULL, elem);
    if (st != PRO_TK_NO_ERROR)
        ProElementFree(&elem);
    return st;
}

static void op_revolve_feature(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    const char *mode_str = NULL;
    if (!jobj_get_string(req, "mode", &mode_str) ||
        (strcmp(mode_str, "protrusion") != 0 && strcmp(mode_str, "cut") != 0)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "revolve_feature requires mode = 'protrusion' or 'cut'.");
        return;
    }
    int is_cut = (strcmp(mode_str, "cut") == 0);

    const char *angle_type_str = "blind";
    jobj_get_string(req, "angle_type", &angle_type_str);
    int is_sym = 0;
    if (strcmp(angle_type_str, "blind") == 0) is_sym = 0;
    else if (strcmp(angle_type_str, "symmetric") == 0) is_sym = 1;
    else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "angle_type must be 'blind' or 'symmetric'.");
        return;
    }

    double angle_deg = 360.0;
    jobj_get_double(req, "angle_deg", &angle_deg);
    if (angle_deg <= 1e-4 || angle_deg > 360.0 + 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "angle_deg must be in (0, 360].");
        return;
    }
    if (angle_deg > 360.0) angle_deg = 360.0;

    int reverse_dir = 0;
    jobj_get_bool(req, "reverse_direction", &reverse_dir);
    int new_body = 0;
    jobj_get_bool(req, "new_body", &new_body);
    int body_id = -1;
    int has_body_id = jobj_get_int(req, "body_id", &body_id) && body_id >= 0;

    const char *view_dir_str = "side_one";
    jobj_get_string(req, "view_dir", &view_dir_str);
    ProSecViewDirType view_dir = (strcmp(view_dir_str, "side_two") == 0)
        ? PRO_SEC_VIEW_DIR_SIDE_TWO : PRO_SEC_VIEW_DIR_SIDE_ONE;

    const char *orient_dir_str = "right";
    jobj_get_string(req, "orient_dir", &orient_dir_str);
    ProSecOrientDirType orient_dir = PRO_SEC_ORIENT_DIR_RIGHT;
    if (strcmp(orient_dir_str, "left") == 0) orient_dir = PRO_SEC_ORIENT_DIR_LEFT;
    else if (strcmp(orient_dir_str, "up") == 0) orient_dir = PRO_SEC_ORIENT_DIR_UP;
    else if (strcmp(orient_dir_str, "down") == 0) orient_dir = PRO_SEC_ORIENT_DIR_DOWN;

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double inv = (len_to_mm > 1e-12) ? (1.0 / len_to_mm) : 1.0;

    /* Axis specification: either internal 2D centerline (axis_2d) or external 3D axis/edge (axis_ref) */
    int use_ext_axis = 0;
    ProModelitem ext_axis_item;
    double cl_p1[2] = {0.0, 0.0}, cl_p2[2] = {0.0, 10.0};
    const jval_t *axis_ref_val = jobj_get(req, "axis_ref");
    const jval_t *axis_2d_val = jobj_get(req, "axis_2d");
    if (axis_ref_val && axis_ref_val->type != J_NULL) {
        use_ext_axis = 1;
        st = resolve_axis_ref(solid, axis_ref_val, &ext_axis_item);
        if (st != PRO_TK_NO_ERROR) {
            /* Also accept straight edge_id as external revolve axis */
            int eid = -1;
            if (axis_ref_val->type == J_OBJECT && jobj_get_int(axis_ref_val, "edge_id", &eid) && eid >= 0) {
                st = ProModelitemInit((ProMdl)solid, eid, PRO_EDGE, &ext_axis_item);
            }
        }
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve external axis_ref for revolve_feature.");
            return;
        }
    } else if (axis_2d_val && axis_2d_val->type == J_OBJECT) {
        double p1_mm[2], p2_mm[2];
        if (!parse_point2(jobj_get(axis_2d_val, "start_mm"), p1_mm) ||
            !parse_point2(jobj_get(axis_2d_val, "end_mm"), p2_mm)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis_2d requires valid start_mm and end_mm [x, y] arrays.");
            return;
        }
        if (hypot(p2_mm[0] - p1_mm[0], p2_mm[1] - p1_mm[1]) < 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis_2d start_mm and end_mm must be distinct.");
            return;
        }
        cl_p1[0] = p1_mm[0] * inv; cl_p1[1] = p1_mm[1] * inv;
        cl_p2[0] = p2_mm[0] * inv; cl_p2[1] = p2_mm[1] * inv;
    } else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "revolve_feature requires either axis_2d or axis_ref.");
        return;
    }

    parsed_section_t sec_spec;
    const char *sec_err = "Invalid section.";
    if (!parse_section_spec(jobj_get(req, "section"), len_to_mm, &sec_spec, &sec_err)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, sec_err);
        return;
    }

    ProModelitem sketch_plane;
    st = resolve_planar_ref(solid, jobj_get(req, "sketch_plane"), &sketch_plane);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve sketch_plane reference.");
        return;
    }

    ProModelitem orient_ref;
    ProModelitem second_perp;
    int has_second_perp = 0;
    const jval_t *orient_val = jobj_get(req, "orient_ref");
    if (orient_val && orient_val->type != J_NULL) {
        st = resolve_orient_ref(solid, orient_val, &orient_ref);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve orient_ref reference.");
            return;
        }
        has_second_perp = find_second_perp_plane(solid, &sketch_plane, &orient_ref, &second_perp);
    } else {
        if (!auto_select_orient_plane(solid, &sketch_plane, &orient_ref, &second_perp, &has_second_perp)) {
            emit_error("reference", PRO_TK_E_NOT_FOUND, 0,
                       "Could not auto-select a perpendicular orient_ref datum plane; supply orient_ref explicitly.");
            return;
        }
    }

    ProSectionShape pre_shape = PRO_SECSHAPE_EMPTY;
    char sec_diag[768] = {0};
    st = prevalidate_section_2d(&sec_spec, &pre_shape, sec_diag, sizeof(sec_diag));
    if (st != PRO_TK_NO_ERROR) {
        emit_error("section", st, 0, sec_diag[0] ? sec_diag : "2D section failed closure/solve validation.");
        return;
    }

    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before revolve.");
        return;
    }

    /* Step 1: Incomplete revolve feature to initialize sketch frame */
    ProElement init_tree = NULL, sec_elem = NULL, setup_plane = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &init_tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_TYPE, PRO_FEAT_PROTRUSION);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_EXT_SURF_CUT_SOLID_TYPE, PRO_REV_FEAT_TYPE_SOLID);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(init_tree, PRO_E_REMOVE_MATERIAL,
                          is_cut ? PRO_REV_MATERIAL_REMOVE : PRO_REV_MATERIAL_ADD);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_FORM, PRO_REVOLVE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEAT_FORM_IS_THIN, PRO_REV_FEAT_FORM_NO_THIN);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(init_tree, PRO_E_STD_FEATURE_NAME, feat_name_w);

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(init_tree, PRO_E_STD_SECTION, &sec_elem);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(sec_elem, PRO_E_STD_SEC_SETUP_PLANE, &setup_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE, &sketch_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_VIEW_DIR, (int)view_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_DIR, (int)orient_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_REF, &orient_ref);

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, init_tree, PRO_FEAT_CR_INCOMPLETE_FEAT, &feat, &errors);
    }
    if (init_tree) ProElementFree(&init_tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("revolve_init", st, 0, "Failed to initialize revolve sketch setup.", &errors, -1, NULL, 0);
        return;
    }

    /* Step 2: Extract tree, populate section (+ centerline if axis_2d), set axis/angle/body, redefine */
    ProElement ext_tree = NULL;
    st = ProFeatureElemtreeExtract(&feat, NULL, PRO_FEAT_EXTRACT_NO_OPTS, &ext_tree);
    if (st != PRO_TK_NO_ERROR || !ext_tree) {
        delete_feature_silent(solid, feat.id);
        emit_error("revolve_extract", st, 0, "Failed to extract element tree for incomplete revolve.");
        return;
    }

    ProElement sketcher_elem = NULL;
    ProSection section = NULL;
    int allocated_section = 0;
    st = elem_get_by_path2(ext_tree, PRO_E_STD_SECTION, PRO_E_SKETCHER, &sketcher_elem);
    if (st == PRO_TK_NO_ERROR && sketcher_elem) {
        ProAppData ptr = NULL;
        if (ProElementSpecialvalueGet(sketcher_elem, NULL, &ptr) == PRO_TK_NO_ERROR && ptr) {
            section = (ProSection)ptr;
        }
    }
    if (!section) {
        st = ProSection2DAlloc(&section);
        if (st == PRO_TK_NO_ERROR) {
            allocated_section = 1;
            if (!sketcher_elem) {
                ProElement std_sec = NULL;
                st = elem_get_or_add_compound(ext_tree, PRO_E_STD_SECTION, &std_sec);
                if (st == PRO_TK_NO_ERROR) {
                    st = ProElementAlloc(PRO_E_SKETCHER, &sketcher_elem);
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
                        if (st == PRO_TK_NO_ERROR)
                            st = ProElemtreeElementAdd(std_sec, NULL, sketcher_elem);
                    }
                }
            } else {
                st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
            }
        }
    }

    if (st == PRO_TK_NO_ERROR && section) {
        ProIntlist existing_ids = NULL;
        int n_existing = 0;
        ProSectionEntityIdsGet(section, &existing_ids, &n_existing);
        if (existing_ids) ProArrayFree((ProArray *)&existing_ids);
        if (n_existing < 2) {
            ProSelection ref_sel = NULL;
            if (ProSelectionAlloc(NULL, &orient_ref, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
            if (has_second_perp && ProSelectionAlloc(NULL, &second_perp, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
        }
        st = add_entities_to_section(section, &sec_spec);
        if (st == PRO_TK_NO_ERROR && !use_ext_axis) {
            Pro2dClinedef cl;
            memset(&cl, 0, sizeof(cl));
            cl.type = PRO_2D_CENTER_LINE;
            cl.end1[0] = cl_p1[0]; cl.end1[1] = cl_p1[1];
            cl.end2[0] = cl_p2[0]; cl.end2[1] = cl_p2[1];
            int cl_id = -1;
            st = ProSectionEntityAdd(section, (Pro2dEntdef *)&cl, &cl_id);
        }
    }

    ProSectionShape solved_shape = PRO_SECSHAPE_EMPTY;
    if (st == PRO_TK_NO_ERROR) {
        const double origin_csys[2] = {0.0, 0.0};
        st = solve_and_validate_closed_section(section, 0, origin_csys, &solved_shape, sec_diag, sizeof(sec_diag));
    }

    ProMatrix loc_mat;
    int has_loc = 0;
    if (st == PRO_TK_NO_ERROR && section && ProSectionLocationGet(section, loc_mat) == PRO_TK_NO_ERROR) {
        has_loc = 1;
    }

    if (st == PRO_TK_NO_ERROR) {
        int dir_val = reverse_dir ? PRO_REV_CR_IN_SIDE_ONE : PRO_REV_CR_IN_SIDE_TWO;
        st = elem_set_or_add_int(ext_tree, PRO_E_STD_DIRECTION, dir_val);
    }
    if (st == PRO_TK_NO_ERROR && is_cut) {
        st = elem_set_or_add_int(ext_tree, PRO_E_STD_MATRLSIDE, PRO_REV_MATERIAL_SIDE_TWO);
    }
    if (st == PRO_TK_NO_ERROR) {
        if (use_ext_axis) {
            st = elem_set_or_add_int(ext_tree, PRO_E_REVOLVE_AXIS_OPT, PRO_REV_AXIS_EXT_REF);
            if (st == PRO_TK_NO_ERROR)
                st = elem_set_or_add_item_ref(ext_tree, PRO_E_REVOLVE_AXIS, &ext_axis_item);
        } else {
            elem_remove_if_present(ext_tree, PRO_E_REVOLVE_AXIS);
            st = elem_set_or_add_int(ext_tree, PRO_E_REVOLVE_AXIS_OPT, PRO_REV_AXIS_INT_REF);
        }
    }
    if (st == PRO_TK_NO_ERROR) {
        ProElement rev_ang = NULL, ang_from = NULL, ang_to = NULL;
        st = elem_get_or_add_compound(ext_tree, PRO_E_REV_ANGLE, &rev_ang);
        if (st == PRO_TK_NO_ERROR) st = elem_get_or_add_compound(rev_ang, PRO_E_REV_ANGLE_FROM, &ang_from);
        if (st == PRO_TK_NO_ERROR) st = elem_get_or_add_compound(rev_ang, PRO_E_REV_ANGLE_TO, &ang_to);
        if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(ang_from, PRO_E_REV_ANGLE_FROM_TYPE, PRO_REV_ANG_FROM_NONE);
        if (st == PRO_TK_NO_ERROR) {
            st = elem_set_or_add_int(ang_to, PRO_E_REV_ANGLE_TO_TYPE,
                                     is_sym ? PRO_REV_ANG_SYMMETRIC : PRO_REV_ANG_TO_ANGLE);
        }
        if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_double(ang_to, PRO_E_REV_ANGLE_TO_VAL, angle_deg);
    }
    if (st == PRO_TK_NO_ERROR) {
        ProElement body_elem = NULL;
        st = elem_get_or_add_compound(ext_tree, PRO_E_BODY, &body_elem);
        if (st == PRO_TK_NO_ERROR) {
            elem_remove_if_present(body_elem, PRO_E_BODY_SELECT);
            if (is_cut) {
                if (has_body_id) {
                    ProModelitem bitem;
                    st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
                    if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
                } else {
                    st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_ALL);
                }
            } else if (new_body) {
                st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
            } else if (has_body_id) {
                ProModelitem bitem;
                st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
                if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
            } else {
                ProSolidBody def_body;
                if (ProSolidDefaultBodyGet(solid, &def_body) == PRO_TK_NO_ERROR) {
                    ProModelitem bitem;
                    st = ProModelitemInit((ProMdl)solid, def_body.id, PRO_BODY, &bitem);
                    if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
                } else {
                    st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
                }
            }
        }
    }

    memset(&errors, 0, sizeof(errors));
    if (st == PRO_TK_NO_ERROR) {
        st = redefine_feature_with_opts(&feat, ext_tree, PRO_FEAT_CR_NO_OPTS, &errors);
    }

    if (allocated_section && section) ProSectionFree(&section);
    ProFeatureElemtreeFree(&feat, ext_tree);

    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, feat.id);
        emit_error_ex("revolve_create", st, 0,
                      sec_diag[0] ? sec_diag : "Failed to create revolved feature.",
                      &errors, feat.id, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, !is_cut, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "mode", &first); jb_str(&out, mode_str);
    jb_key(&out, "angle_type", &first); jb_str(&out, angle_type_str);
    jb_key(&out, "angle_deg", &first); jb_double(&out, angle_deg);
    jb_key(&out, "axis_mode", &first); jb_str(&out, use_ext_axis ? "external" : "internal_2d");
    if (has_loc) {
        double orig_mm[3] = {loc_mat[3][0] * len_to_mm, loc_mat[3][1] * len_to_mm, loc_mat[3][2] * len_to_mm};
        double xax[3] = {loc_mat[0][0], loc_mat[0][1], loc_mat[0][2]};
        double yax[3] = {loc_mat[1][0], loc_mat[1][1], loc_mat[1][2]};
        double zax[3] = {loc_mat[2][0], loc_mat[2][1], loc_mat[2][2]};
        jb_key(&out, "sketch_origin_mm", &first); jb_vec3(&out, orig_mm);
        jb_key(&out, "sketch_x_axis", &first); jb_vec3(&out, xax);
        jb_key(&out, "sketch_y_axis", &first); jb_vec3(&out, yax);
        jb_key(&out, "sketch_normal", &first); jb_vec3(&out, zax);
    }
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                    P1 OP 8: hole_feature                                  */
/* ========================================================================= */

static void op_hole_feature(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    const char *placement_str = NULL;
    if (!jobj_get_string(req, "placement_type", &placement_str) ||
        (strcmp(placement_str, "linear") != 0 && strcmp(placement_str, "coaxial") != 0)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "hole_feature requires placement_type = 'linear' or 'coaxial'.");
        return;
    }
    int is_coaxial = (strcmp(placement_str, "coaxial") == 0);

    double diam_mm = 0.0;
    if (!jobj_get_double(req, "diameter_mm", &diam_mm) || diam_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "hole_feature requires positive diameter_mm.");
        return;
    }

    const char *depth_type_str = "through_all";
    jobj_get_string(req, "depth_type", &depth_type_str);
    int depth_mode = 1; /* 0=blind, 1=through_all, 2=through_next, 3=symmetric */
    if (strcmp(depth_type_str, "blind") == 0) depth_mode = 0;
    else if (strcmp(depth_type_str, "through_all") == 0) depth_mode = 1;
    else if (strcmp(depth_type_str, "through_next") == 0) depth_mode = 2;
    else if (strcmp(depth_type_str, "symmetric") == 0) depth_mode = 3;
    else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "depth_type must be blind, through_all, through_next, or symmetric.");
        return;
    }

    double depth_mm = 0.0;
    if (depth_mode == 0 || depth_mode == 3) {
        if (!jobj_get_double(req, "depth_mm", &depth_mm) || depth_mm <= 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Positive depth_mm is required for blind/symmetric hole.");
            return;
        }
    }

    int reverse_dir = 0;
    jobj_get_bool(req, "reverse_direction", &reverse_dir);

    int has_cbore = 0, has_csink = 0;
    double cbore_diam_mm = 0.0, cbore_depth_mm = 0.0;
    double csink_diam_mm = 0.0, csink_angle_deg = 90.0;
    const jval_t *cb_val = jobj_get(req, "counterbore");
    if (cb_val && cb_val->type == J_OBJECT) {
        if (!jobj_get_double(cb_val, "diameter_mm", &cbore_diam_mm) || cbore_diam_mm <= diam_mm + 1e-6 ||
            !jobj_get_double(cb_val, "depth_mm", &cbore_depth_mm) || cbore_depth_mm <= 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0,
                       "counterbore requires diameter_mm > hole diameter_mm and positive depth_mm.");
            return;
        }
        has_cbore = 1;
    }
    const jval_t *cs_val = jobj_get(req, "countersink");
    if (cs_val && cs_val->type == J_OBJECT) {
        if (!jobj_get_double(cs_val, "diameter_mm", &csink_diam_mm) || csink_diam_mm <= diam_mm + 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "countersink requires diameter_mm > hole diameter_mm.");
            return;
        }
        jobj_get_double(cs_val, "angle_deg", &csink_angle_deg);
        if (csink_angle_deg <= 1.0 || csink_angle_deg >= 179.0) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "countersink angle_deg must be in (1, 179).");
            return;
        }
        has_csink = 1;
    }
    int is_custom = (has_cbore || has_csink);
    if (is_custom && depth_mode == 3) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "symmetric depth_type is only supported for straight holes (without counterbore/countersink).");
        return;
    }

    double drill_tip_angle_deg = 118.0;
    jobj_get_double(req, "drill_tip_angle_deg", &drill_tip_angle_deg);
    if (drill_tip_angle_deg <= 1.0 || drill_tip_angle_deg >= 179.0) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "drill_tip_angle_deg must be in (1, 179).");
        return;
    }

    int body_id = -1;
    int has_body_id = jobj_get_int(req, "body_id", &body_id) && body_id >= 0;

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid feature name.");
            return;
        }
        has_name = 1;
    }

    /* Placement references */
    ProModelitem prim_surf, ref1, ref2, coax_axis;
    double dist1_mm = 0.0, dist2_mm = 0.0;
    st = resolve_planar_ref(solid, jobj_get(req, "placement_surface"), &prim_surf);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve placement_surface for hole_feature.");
        return;
    }
    if (is_coaxial) {
        st = resolve_axis_ref(solid, jobj_get(req, "axis"), &coax_axis);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve coaxial axis reference for hole_feature.");
            return;
        }
    } else {
        st = resolve_direction_ref(solid, jobj_get(req, "dim_ref1"), &ref1);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve dim_ref1 for linear hole placement.");
            return;
        }
        st = resolve_direction_ref(solid, jobj_get(req, "dim_ref2"), &ref2);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve dim_ref2 for linear hole placement.");
            return;
        }
        if (!jobj_get_double(req, "dist1_mm", &dist1_mm) || !jobj_get_double(req, "dist2_mm", &dist2_mm)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Linear hole placement requires dist1_mm and dist2_mm.");
            return;
        }
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double inv = (len_to_mm > 1e-12) ? (1.0 / len_to_mm) : 1.0;

    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before creating hole.");
        return;
    }

    ProElement tree = NULL, hle_com = NULL, hle_plc = NULL, body_elem = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(tree, PRO_E_FEATURE_TYPE, PRO_FEAT_HOLE);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(tree, PRO_E_FEATURE_FORM,
                          is_custom ? PRO_HLE_TYPE_SKETCHED : PRO_HLE_TYPE_STRAIGHT);
    }

    /* PRO_E_HLE_COM */
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_HLE_COM, &hle_com);
    if (st == PRO_TK_NO_ERROR && !is_custom) {
        /* Straight Hole */
        st = elem_add_int(hle_com, PRO_E_HLE_TYPE_NEW, PRO_HLE_NEW_TYPE_STRAIGHT);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_MAKE_LIGHTWT, PRO_HLE_REGULAR);
        if (st == PRO_TK_NO_ERROR) st = elem_add_double(hle_com, PRO_E_DIAMETER, diam_mm * inv);

        ProElement std_dep = NULL, dep_to = NULL, dep_from = NULL;
        if (st == PRO_TK_NO_ERROR) st = elem_add_compound(hle_com, PRO_E_HOLE_STD_DEPTH, &std_dep);
        if (st == PRO_TK_NO_ERROR) st = elem_add_compound(std_dep, PRO_E_HOLE_DEPTH_TO, &dep_to);
        if (st == PRO_TK_NO_ERROR) st = elem_add_compound(std_dep, PRO_E_HOLE_DEPTH_FROM, &dep_from);

        if (st == PRO_TK_NO_ERROR) {
            if (depth_mode == 3) {
                /* Per ProHole.h Note 6: symmetric straight hole */
                st = elem_add_int(dep_to, PRO_E_HOLE_DEPTH_TO_TYPE, PRO_HLE_STRGHT_SYM_DEPTH);
                if (st == PRO_TK_NO_ERROR) st = elem_add_int(dep_from, PRO_E_HOLE_DEPTH_FROM_TYPE, PRO_HLE_STRGHT_NONE_DEPTH);
                if (st == PRO_TK_NO_ERROR) st = elem_add_double(dep_from, PRO_E_EXT_DEPTH_FROM_VALUE, depth_mm * inv);
            } else {
                ProHleStraightDepType dt = PRO_HLE_STRGHT_THRU_ALL_DEPTH;
                if (depth_mode == 0) dt = PRO_HLE_STRGHT_BLIND_DEPTH;
                else if (depth_mode == 2) dt = PRO_HLE_STRGHT_THRU_NEXT_DEPTH;
                if (!reverse_dir) {
                    st = elem_add_int(dep_to, PRO_E_HOLE_DEPTH_TO_TYPE, dt);
                    if (st == PRO_TK_NO_ERROR && depth_mode == 0)
                        st = elem_add_double(dep_to, PRO_E_EXT_DEPTH_TO_VALUE, depth_mm * inv);
                    if (st == PRO_TK_NO_ERROR)
                        st = elem_add_int(dep_from, PRO_E_HOLE_DEPTH_FROM_TYPE, PRO_HLE_STRGHT_NONE_DEPTH);
                } else {
                    st = elem_add_int(dep_to, PRO_E_HOLE_DEPTH_TO_TYPE, PRO_HLE_STRGHT_NONE_DEPTH);
                    if (st == PRO_TK_NO_ERROR)
                        st = elem_add_int(dep_from, PRO_E_HOLE_DEPTH_FROM_TYPE, dt);
                    if (st == PRO_TK_NO_ERROR && depth_mode == 0)
                        st = elem_add_double(dep_from, PRO_E_EXT_DEPTH_FROM_VALUE, depth_mm * inv);
                }
            }
        }
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_TOP_CLEARANCE, PRO_HOLE_GEN_CLRNCE);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_ADD_PARAMETERS, PRO_HOLE_NO_PARAMETERS_FLAG);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_ADD_NOTE, PRO_HOLE_NO_NOTE_FLAG);
    } else if (st == PRO_TK_NO_ERROR && is_custom) {
        /* Custom Hole (with Counterbore and/or Countersink) */
        st = elem_add_int(hle_com, PRO_E_HLE_TYPE_NEW, PRO_HLE_CUSTOM_TYPE);
        if (st == PRO_TK_NO_ERROR)
            st = elem_add_int(hle_com, PRO_E_HLE_ADD_CBORE, has_cbore ? PRO_HLE_ADD_CBORE : PRO_HLE_NO_CBORE);
        if (st == PRO_TK_NO_ERROR)
            st = elem_add_int(hle_com, PRO_E_HLE_ADD_CSINK, has_csink ? PRO_HLE_ADD_CSINK : PRO_HLE_NO_CSINK);
        if (st == PRO_TK_NO_ERROR)
            st = elem_add_double(hle_com, PRO_E_HLE_HOLEDIAM, diam_mm * inv);
        if (st == PRO_TK_NO_ERROR) {
            ProHleStdDepType sdt = PRO_HLE_STD_THRU_ALL_DEPTH;
            if (depth_mode == 0) sdt = PRO_HLE_STD_VAR_DEPTH;
            else if (depth_mode == 2) sdt = PRO_HLE_STD_THRU_NEXT_DEPTH;
            st = elem_add_int(hle_com, PRO_E_HLE_DEPTH, sdt);
        }
        if (st == PRO_TK_NO_ERROR && has_csink) {
            st = elem_add_double(hle_com, PRO_E_HLE_CSINKANGLE, csink_angle_deg);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(hle_com, PRO_E_HLE_CSINKDIAM, csink_diam_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR && has_cbore) {
            st = elem_add_double(hle_com, PRO_E_HLE_CBOREDEPTH, cbore_depth_mm * inv);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(hle_com, PRO_E_HLE_CBOREDIAM, cbore_diam_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR && depth_mode == 0) {
            st = elem_add_int(hle_com, PRO_E_HLE_DEPTH_DIM_TYPE, PRO_HLE_DEP_SHOULDER_DIM_SCHEME);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(hle_com, PRO_E_HLE_DRILLANGLE, drill_tip_angle_deg);
            if (st == PRO_TK_NO_ERROR) st = elem_add_double(hle_com, PRO_E_HLE_DRILLDEPTH, depth_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR) {
            st = elem_add_int(hle_com, PRO_E_HLE_CRDIR_FLIP,
                              reverse_dir ? PRO_HLE_CR_IN_SIDE_TWO : PRO_HLE_CR_IN_SIDE_ONE);
        }
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_ADD_EXIT_CSINK, PRO_HLE_NO_EXIT_CSINK);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_ADD_PARAMETERS, PRO_HOLE_NO_PARAMETERS_FLAG);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_ADD_NOTE, PRO_HOLE_NO_NOTE_FLAG);
        if (st == PRO_TK_NO_ERROR) st = elem_add_int(hle_com, PRO_E_HLE_TOP_CLEARANCE, PRO_HOLE_GEN_CLRNCE);
    }

    /* PRO_E_HLE_PLACEMENT */
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_HLE_PLACEMENT, &hle_plc);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(hle_plc, PRO_E_HLE_PRIM_REF, &prim_surf);
    if (st == PRO_TK_NO_ERROR && is_coaxial) {
        st = elem_add_int(hle_plc, PRO_E_HLE_PL_TYPE, PRO_HLE_PL_TYPE_COAX);
        if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(hle_plc, PRO_E_HLE_AXIS, &coax_axis);
    } else if (st == PRO_TK_NO_ERROR) {
        int align1 = (fabs(dist1_mm) < 1e-6);
        int align2 = (fabs(dist2_mm) < 1e-6);
        st = elem_add_int(hle_plc, PRO_E_HLE_PL_TYPE, PRO_HLE_PL_TYPE_LIN);
        if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(hle_plc, PRO_E_HLE_DIM_REF1, &ref1);
        if (st == PRO_TK_NO_ERROR)
            st = elem_add_int(hle_plc, PRO_E_HLE_PLC_ALIGN_OPT1, align1 ? PRO_HLE_PLC_ALIGN : PRO_HLE_PLC_NOT_ALIGN);
        if (st == PRO_TK_NO_ERROR && !align1)
            st = elem_add_double(hle_plc, PRO_E_HLE_DIM_DIST1, dist1_mm * inv);
        if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(hle_plc, PRO_E_HLE_DIM_REF2, &ref2);
        if (st == PRO_TK_NO_ERROR)
            st = elem_add_int(hle_plc, PRO_E_HLE_PLC_ALIGN_OPT2, align2 ? PRO_HLE_PLC_ALIGN : PRO_HLE_PLC_NOT_ALIGN);
        if (st == PRO_TK_NO_ERROR && !align2)
            st = elem_add_double(hle_plc, PRO_E_HLE_DIM_DIST2, dist2_mm * inv);
    }

    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(tree, PRO_E_STD_FEATURE_NAME, feat_name_w);

    /* PRO_E_BODY (Per ProHole.h Table 5, PRO_BODY_USE_ALL is disallowed for through_next) */
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(tree, PRO_E_BODY, &body_elem);
    if (st == PRO_TK_NO_ERROR) {
        if (has_body_id) {
            ProModelitem bitem;
            st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
            if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
        } else if (depth_mode == 2) {
            ProSolidBody def_body;
            if (ProSolidDefaultBodyGet(solid, &def_body) == PRO_TK_NO_ERROR) {
                ProModelitem bitem;
                st = ProModelitemInit((ProMdl)solid, def_body.id, PRO_BODY, &bitem);
                if (st == PRO_TK_NO_ERROR) st = elem_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
            } else {
                st = elem_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_ALL);
            }
        } else {
            st = elem_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_ALL);
        }
    }

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, tree, PRO_FEAT_CR_NO_OPTS, &feat, &errors);
    }
    if (tree) ProElementFree(&tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("hole_create", st, 0, "Failed to create hole feature.", &errors, -1, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, 0, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "placement_type", &first); jb_str(&out, placement_str);
    jb_key(&out, "diameter_mm", &first); jb_double(&out, diam_mm);
    jb_key(&out, "depth_type", &first); jb_str(&out, depth_type_str);
    if (depth_mode == 0 || depth_mode == 3) {
        jb_key(&out, "depth_mm", &first); jb_double(&out, depth_mm);
    }
    if (has_cbore) {
        jb_key(&out, "cbore_diameter_mm", &first); jb_double(&out, cbore_diam_mm);
        jb_key(&out, "cbore_depth_mm", &first); jb_double(&out, cbore_depth_mm);
    }
    if (has_csink) {
        jb_key(&out, "csink_diameter_mm", &first); jb_double(&out, csink_diam_mm);
        jb_key(&out, "csink_angle_deg", &first); jb_double(&out, csink_angle_deg);
    }
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                    P1 OP 9: assembly_cutout                               */
/* ========================================================================= */

static void op_assembly_cutout(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_ASSEMBLY;
    ProError st = resolve_solid(req, &solid, &mtype, 0);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target assembly is not loaded in the attached Creo session.");
        return;
    }
    if (mtype != PRO_MDL_ASSEMBLY) {
        emit_error("input", PRO_TK_INVALID_TYPE, 0, "assembly_cutout requires an assembly (.asm) model.");
        return;
    }

    const char *depth_type_str = "through_all";
    jobj_get_string(req, "depth_type", &depth_type_str);
    int depth_mode = 2; /* 0=blind, 1=symmetric, 2=through_all */
    if (strcmp(depth_type_str, "blind") == 0) depth_mode = 0;
    else if (strcmp(depth_type_str, "symmetric") == 0) depth_mode = 1;
    else if (strcmp(depth_type_str, "through_all") == 0) depth_mode = 2;
    else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "depth_type must be blind, symmetric, or through_all.");
        return;
    }

    double depth_mm = 0.0;
    if (depth_mode != 2) {
        if (!jobj_get_double(req, "depth_mm", &depth_mm) || depth_mm <= 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Positive depth_mm is required for blind/symmetric assembly_cutout.");
            return;
        }
    }

    int reverse_dir = 0;
    jobj_get_bool(req, "reverse_direction", &reverse_dir);
    int visible_in_parts = 0;
    jobj_get_bool(req, "visible_in_parts", &visible_in_parts);

    const char *view_dir_str = "side_one";
    jobj_get_string(req, "view_dir", &view_dir_str);
    ProSecViewDirType view_dir = (strcmp(view_dir_str, "side_two") == 0)
        ? PRO_SEC_VIEW_DIR_SIDE_TWO : PRO_SEC_VIEW_DIR_SIDE_ONE;

    const char *orient_dir_str = "right";
    jobj_get_string(req, "orient_dir", &orient_dir_str);
    ProSecOrientDirType orient_dir = PRO_SEC_ORIENT_DIR_RIGHT;
    if (strcmp(orient_dir_str, "left") == 0) orient_dir = PRO_SEC_ORIENT_DIR_LEFT;
    else if (strcmp(orient_dir_str, "up") == 0) orient_dir = PRO_SEC_ORIENT_DIR_UP;
    else if (strcmp(orient_dir_str, "down") == 0) orient_dir = PRO_SEC_ORIENT_DIR_DOWN;

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid feature name.");
            return;
        }
        has_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);

    parsed_section_t sec_spec;
    const char *sec_err = "Invalid section.";
    if (!parse_section_spec(jobj_get(req, "section"), len_to_mm, &sec_spec, &sec_err)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, sec_err);
        return;
    }

    ProModelitem sketch_plane;
    st = resolve_planar_ref(solid, jobj_get(req, "sketch_plane"), &sketch_plane);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("reference", st, 0, "Could not resolve sketch_plane reference in assembly.");
        return;
    }

    ProModelitem orient_ref;
    ProModelitem second_perp;
    int has_second_perp = 0;
    const jval_t *orient_val = jobj_get(req, "orient_ref");
    if (orient_val && orient_val->type != J_NULL) {
        st = resolve_orient_ref(solid, orient_val, &orient_ref);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve orient_ref reference in assembly.");
            return;
        }
        has_second_perp = find_second_perp_plane(solid, &sketch_plane, &orient_ref, &second_perp);
    } else {
        if (!auto_select_orient_plane(solid, &sketch_plane, &orient_ref, &second_perp, &has_second_perp)) {
            emit_error("reference", PRO_TK_E_NOT_FOUND, 0,
                       "Could not auto-select a perpendicular orient_ref datum plane in assembly.");
            return;
        }
    }

    ProSectionShape pre_shape = PRO_SECSHAPE_EMPTY;
    char sec_diag[768] = {0};
    st = prevalidate_section_2d(&sec_spec, &pre_shape, sec_diag, sizeof(sec_diag));
    if (st != PRO_TK_NO_ERROR) {
        emit_error("section", st, 0, sec_diag[0] ? sec_diag : "2D section failed closure/solve validation.");
        return;
    }

    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read assembly volume before cutout.");
        return;
    }

    /* Step 1: Incomplete assembly cut extrude to initialize sketch frame */
    ProElement init_tree = NULL, sec_elem = NULL, setup_plane = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &init_tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_TYPE, PRO_FEAT_PROTRUSION);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_EXT_SURF_CUT_SOLID_TYPE, PRO_EXT_FEAT_TYPE_SOLID);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_REMOVE_MATERIAL, PRO_EXT_MATERIAL_REMOVE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_FORM, PRO_EXTRUDE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEAT_FORM_IS_THIN, PRO_EXT_FEAT_FORM_NO_THIN);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(init_tree, PRO_E_STD_FEATURE_NAME, feat_name_w);

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(init_tree, PRO_E_STD_SECTION, &sec_elem);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(sec_elem, PRO_E_STD_SEC_SETUP_PLANE, &setup_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE, &sketch_plane);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_VIEW_DIR, (int)view_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_DIR, (int)orient_dir);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(setup_plane, PRO_E_STD_SEC_PLANE_ORIENT_REF, &orient_ref);

    ProFeature feat;
    memset(&feat, 0, sizeof(feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, init_tree, PRO_FEAT_CR_INCOMPLETE_FEAT, &feat, &errors);
    }
    if (init_tree) ProElementFree(&init_tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("assembly_cutout_init", st, 0, "Failed to initialize assembly cutout sketch setup.", &errors, -1, NULL, 0);
        return;
    }

    ProElement ext_tree = NULL;
    st = ProFeatureElemtreeExtract(&feat, NULL, PRO_FEAT_EXTRACT_NO_OPTS, &ext_tree);
    if (st != PRO_TK_NO_ERROR || !ext_tree) {
        delete_feature_silent(solid, feat.id);
        emit_error("assembly_cutout_extract", st, 0, "Failed to extract element tree for incomplete assembly cutout.");
        return;
    }

    ProElement sketcher_elem = NULL;
    ProSection section = NULL;
    int allocated_section = 0;
    st = elem_get_by_path2(ext_tree, PRO_E_STD_SECTION, PRO_E_SKETCHER, &sketcher_elem);
    if (st == PRO_TK_NO_ERROR && sketcher_elem) {
        ProAppData ptr = NULL;
        if (ProElementSpecialvalueGet(sketcher_elem, NULL, &ptr) == PRO_TK_NO_ERROR && ptr) {
            section = (ProSection)ptr;
        }
    }
    if (!section) {
        st = ProSection2DAlloc(&section);
        if (st == PRO_TK_NO_ERROR) {
            allocated_section = 1;
            if (!sketcher_elem) {
                ProElement std_sec = NULL;
                st = elem_get_or_add_compound(ext_tree, PRO_E_STD_SECTION, &std_sec);
                if (st == PRO_TK_NO_ERROR) {
                    st = ProElementAlloc(PRO_E_SKETCHER, &sketcher_elem);
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
                        if (st == PRO_TK_NO_ERROR)
                            st = ProElemtreeElementAdd(std_sec, NULL, sketcher_elem);
                    }
                }
            } else {
                st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
            }
        }
    }

    if (st == PRO_TK_NO_ERROR && section) {
        ProIntlist existing_ids = NULL;
        int n_existing = 0;
        ProSectionEntityIdsGet(section, &existing_ids, &n_existing);
        if (existing_ids) ProArrayFree((ProArray *)&existing_ids);
        if (n_existing < 2) {
            ProSelection ref_sel = NULL;
            if (ProSelectionAlloc(NULL, &orient_ref, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
            if (has_second_perp && ProSelectionAlloc(NULL, &second_perp, &ref_sel) == PRO_TK_NO_ERROR) {
                int pid = -1;
                ProSectionEntityFromProjection(section, ref_sel, &pid);
                ProSelectionFree(&ref_sel);
            }
        }
        int use_im_circle = (sec_spec.kind == SEC_CIRCLE &&
                             (fabs(sec_spec.cx) < 1e-4 || fabs(sec_spec.cy) < 1e-4));
        if (use_im_circle)
            ProSectionIntentManagerModeSet(section, PRO_B_TRUE);
        st = add_entities_to_section(section, &sec_spec);
        if (st == PRO_TK_NO_ERROR && use_im_circle) {
            st = ProSectionIntentManagerModeSet(section, PRO_B_FALSE);
            if (st == PRO_TK_NO_ERROR) {
                ProIntlist dim_ids = NULL;
                int n_dims = 0;
                if (ProSecdimIdsGet(section, &dim_ids, &n_dims) == PRO_TK_NO_ERROR && dim_ids) {
                    for (int di = 0; di < n_dims; ++di) {
                        ProSecdimType dtype = PRO_TK_DIM_TYPE_UNKNOWN;
                        if (ProSecdimTypeGet(section, dim_ids[di], &dtype) == PRO_TK_NO_ERROR) {
                            if (dtype == PRO_TK_DIM_DIA)
                                ProSecdimValueSet(section, dim_ids[di], 2.0 * sec_spec.radius);
                            else if (dtype == PRO_TK_DIM_RAD)
                                ProSecdimValueSet(section, dim_ids[di], sec_spec.radius);
                        }
                    }
                    ProArrayFree((ProArray *)&dim_ids);
                }
                ProWSecerror im_err = NULL;
                if (ProSecerrorAlloc(&im_err) == PRO_TK_NO_ERROR) {
                    st = ProSectionRegenerate(section, &im_err);
                    if (st != PRO_TK_NO_ERROR)
                        format_sec_errors(&im_err, "ProSectionRegenerate(IM)", st, sec_diag, sizeof(sec_diag));
                    ProSecerrorFree(&im_err);
                }
            }
        }
    }

    ProSectionShape solved_shape = PRO_SECSHAPE_EMPTY;
    if (st == PRO_TK_NO_ERROR) {
        if (sec_spec.kind == SEC_CIRCLE && (fabs(sec_spec.cx) < 1e-4 || fabs(sec_spec.cy) < 1e-4)) {
            st = ProSectionShapeGet(section, &solved_shape);
            if (st == PRO_TK_NO_ERROR &&
                solved_shape != PRO_SECSHAPE_1_CLOSED_LOOP &&
                solved_shape != PRO_SECSHAPE_MULTI_CLOSED_LOOPS) {
                snprintf(sec_diag, sizeof(sec_diag), "Circle section is not closed (shape=%d).", (int)solved_shape);
                st = PRO_TK_NOT_VALID;
            }
        } else {
            const double origin_csys[2] = {0.0, 0.0};
            st = solve_and_validate_closed_section(section, 0, origin_csys, &solved_shape, sec_diag, sizeof(sec_diag));
        }
    }

    /* Direction, material side, depth (NO PRO_E_BODY on assembly-level cut!) */
    if (st == PRO_TK_NO_ERROR) {
        int dir_val = reverse_dir ? PRO_EXT_CR_IN_SIDE_TWO : PRO_EXT_CR_IN_SIDE_ONE;
        st = elem_set_or_add_int(ext_tree, PRO_E_STD_DIRECTION, dir_val);
    }
    if (st == PRO_TK_NO_ERROR) {
        st = elem_set_or_add_int(ext_tree, PRO_E_STD_MATRLSIDE, PRO_EXT_MATERIAL_SIDE_TWO);
    }
    if (st == PRO_TK_NO_ERROR) {
        ProElement ext_depth = NULL, depth_from = NULL, depth_to = NULL;
        st = elem_get_or_add_compound(ext_tree, PRO_E_STD_EXT_DEPTH, &ext_depth);
        if (st == PRO_TK_NO_ERROR) st = elem_get_or_add_compound(ext_depth, PRO_E_EXT_DEPTH_FROM, &depth_from);
        if (st == PRO_TK_NO_ERROR) st = elem_get_or_add_compound(ext_depth, PRO_E_EXT_DEPTH_TO, &depth_to);
        if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(depth_from, PRO_E_EXT_DEPTH_FROM_TYPE, PRO_EXT_DEPTH_FROM_NONE);
        if (st == PRO_TK_NO_ERROR) {
            if (depth_mode == 0) {
                st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_TO_BLIND);
                if (st == PRO_TK_NO_ERROR)
                    st = elem_set_or_add_double(depth_to, PRO_E_EXT_DEPTH_TO_VALUE, depth_mm / len_to_mm);
            } else if (depth_mode == 1) {
                st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_SYMMETRIC);
                if (st == PRO_TK_NO_ERROR)
                    st = elem_set_or_add_double(depth_to, PRO_E_EXT_DEPTH_TO_VALUE, depth_mm / len_to_mm);
            } else {
                st = elem_set_or_add_int(depth_to, PRO_E_EXT_DEPTH_TO_TYPE, PRO_EXT_DEPTH_TO_ALL);
            }
        }
    }

    elem_remove_if_present(ext_tree, PRO_E_BODY);

    /* Configure PRO_E_INT_PARTS (ProFeatIntr.h): array of PRO_E_FEATURE_INTERSECTION compounds */
    int explicit_comp_count = 0;
    if (st == PRO_TK_NO_ERROR) {
        elem_remove_if_present(ext_tree, PRO_E_INT_PARTS);
        ProElement int_parts = NULL;
        st = ProElementAlloc(PRO_E_INT_PARTS, &int_parts);
        if (st != PRO_TK_NO_ERROR) {
            snprintf(sec_diag, sizeof(sec_diag), "ProElementAlloc(PRO_E_INT_PARTS) failed (code=%d).", (int)st);
        }

        ProElement *intr_arr = NULL;
        if (st == PRO_TK_NO_ERROR) {
            st = ProArrayAlloc(0, sizeof(ProElement), 2, (ProArray *)&intr_arr);
        }

        const jval_t *comp_ids = jobj_get(req, "component_ids");
        const jval_t *comp_paths = jobj_get(req, "component_paths");
        int has_explicit = ((comp_ids && comp_ids->type == J_ARRAY && comp_ids->u.array.count > 0) ||
                            (comp_paths && comp_paths->type == J_ARRAY && comp_paths->u.array.count > 0));

        if (st == PRO_TK_NO_ERROR && has_explicit) {
            if (comp_ids && comp_ids->type == J_ARRAY) {
                for (size_t i = 0; i < comp_ids->u.array.count && st == PRO_TK_NO_ERROR; ++i) {
                    const jval_t *v = comp_ids->u.array.items[i];
                    if (!v || v->type != J_NUMBER) {
                        st = PRO_TK_BAD_INPUTS;
                        break;
                    }
                    ProIdTable id_tab;
                    memset(id_tab, 0, sizeof(id_tab));
                    id_tab[0] = (int)v->u.number;
                    ProAsmcomppath cpath;
                    ProReference ref = NULL;
                    ProElement intr = NULL, pelem = NULL;
                    const char *fail_step = "";

                    st = ProAsmcomppathInit(solid, id_tab, 1, &cpath);
                    if (st != PRO_TK_NO_ERROR) fail_step = "AsmcomppathInit";
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProReferenceAlloc(&ref);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ReferenceAlloc";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProReferenceSet(ref, &cpath, NULL);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ReferenceSet";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementAlloc(PRO_E_FEATURE_INTERSECTION, &intr);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AllocIntersection";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementAlloc(PRO_E_FEATURE_INTERSECT_PART, &pelem);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AllocIntersectPart";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementReferenceSet(pelem, ref);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ElementReferenceSet";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElemtreeElementAdd(intr, NULL, pelem);
                        if (st != PRO_TK_NO_ERROR) {
                            fail_step = "AddPartToIntr";
                            ProElementFree(&pelem);
                        }
                    } else if (pelem) {
                        ProElementFree(&pelem);
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = elem_add_int(intr, PRO_E_FEATURE_INTERSECT_LEVEL, visible_in_parts ? 1 : 0);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AddLevel";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProArrayObjectAdd((ProArray *)&intr_arr, PRO_VALUE_UNUSED, 1, &intr);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ArrayAdd";
                        else ++explicit_comp_count;
                    } else if (intr) {
                        ProElementFree(&intr);
                    }
                    if (ref) ProReferenceFree(ref);
                    if (st != PRO_TK_NO_ERROR)
                        snprintf(sec_diag, sizeof(sec_diag),
                                 "Explicit component_id %d failed at %s (code=%d).",
                                 id_tab[0], fail_step, (int)st);
                }
            }
            if (comp_paths && comp_paths->type == J_ARRAY) {
                for (size_t i = 0; i < comp_paths->u.array.count && st == PRO_TK_NO_ERROR; ++i) {
                    const jval_t *p = comp_paths->u.array.items[i];
                    if (!p || p->type != J_ARRAY || p->u.array.count == 0 || p->u.array.count > PRO_MAX_ASSEM_LEVEL) {
                        st = PRO_TK_BAD_INPUTS;
                        break;
                    }
                    ProIdTable id_tab;
                    memset(id_tab, 0, sizeof(id_tab));
                    int depth = (int)p->u.array.count;
                    for (int k = 0; k < depth; ++k) {
                        if (!p->u.array.items[k] || p->u.array.items[k]->type != J_NUMBER) {
                            st = PRO_TK_BAD_INPUTS;
                            break;
                        }
                        id_tab[k] = (int)p->u.array.items[k]->u.number;
                    }
                    if (st != PRO_TK_NO_ERROR) break;
                    ProAsmcomppath cpath;
                    ProReference ref = NULL;
                    ProElement intr = NULL, pelem = NULL;
                    const char *fail_step = "";

                    st = ProAsmcomppathInit(solid, id_tab, depth, &cpath);
                    if (st != PRO_TK_NO_ERROR) fail_step = "AsmcomppathInit";
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProReferenceAlloc(&ref);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ReferenceAlloc";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProReferenceSet(ref, &cpath, NULL);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ReferenceSet";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementAlloc(PRO_E_FEATURE_INTERSECTION, &intr);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AllocIntersection";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementAlloc(PRO_E_FEATURE_INTERSECT_PART, &pelem);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AllocIntersectPart";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElementReferenceSet(pelem, ref);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ElementReferenceSet";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProElemtreeElementAdd(intr, NULL, pelem);
                        if (st != PRO_TK_NO_ERROR) {
                            fail_step = "AddPartToIntr";
                            ProElementFree(&pelem);
                        }
                    } else if (pelem) {
                        ProElementFree(&pelem);
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = elem_add_int(intr, PRO_E_FEATURE_INTERSECT_LEVEL, visible_in_parts ? depth : 0);
                        if (st != PRO_TK_NO_ERROR) fail_step = "AddLevel";
                    }
                    if (st == PRO_TK_NO_ERROR) {
                        st = ProArrayObjectAdd((ProArray *)&intr_arr, PRO_VALUE_UNUSED, 1, &intr);
                        if (st != PRO_TK_NO_ERROR) fail_step = "ArrayAdd";
                        else ++explicit_comp_count;
                    } else if (intr) {
                        ProElementFree(&intr);
                    }
                    if (ref) ProReferenceFree(ref);
                    if (st != PRO_TK_NO_ERROR)
                        snprintf(sec_diag, sizeof(sec_diag),
                                 "Explicit component_path[%zu] failed at %s (code=%d).",
                                 i, fail_step, (int)st);
                }
            }
        } else if (st == PRO_TK_NO_ERROR) {
            /* Auto-select intersected components (ProFeatIntr.h Note 1 & Note 2):
               Reference any object in top-level assembly (sketch_plane) with level 0 (asm) or -1 (parts). */
            ProElement intr = NULL;
            const char *fail_step = "";
            st = ProElementAlloc(PRO_E_FEATURE_INTERSECTION, &intr);
            if (st != PRO_TK_NO_ERROR) fail_step = "AllocIntersection";
            if (st == PRO_TK_NO_ERROR) {
                st = elem_add_item_ref(intr, PRO_E_FEATURE_INTERSECT_PART, &sketch_plane);
                if (st != PRO_TK_NO_ERROR) fail_step = "AddItemRef";
            }
            if (st == PRO_TK_NO_ERROR) {
                st = elem_add_int(intr, PRO_E_FEATURE_INTERSECT_LEVEL, visible_in_parts ? -1 : 0);
                if (st != PRO_TK_NO_ERROR) fail_step = "AddLevel";
            }
            if (st == PRO_TK_NO_ERROR) {
                st = ProArrayObjectAdd((ProArray *)&intr_arr, PRO_VALUE_UNUSED, 1, &intr);
                if (st != PRO_TK_NO_ERROR) fail_step = "ArrayAdd";
            } else if (intr) {
                ProElementFree(&intr);
            }
            if (st != PRO_TK_NO_ERROR)
                snprintf(sec_diag, sizeof(sec_diag),
                         "Auto-intersection entry failed at %s (code=%d).", fail_step, (int)st);
        }

        if (st == PRO_TK_NO_ERROR) {
            st = ProElemtreeElementAdd(ext_tree, NULL, int_parts);
            if (st != PRO_TK_NO_ERROR) {
                snprintf(sec_diag, sizeof(sec_diag), "Add PRO_E_INT_PARTS to ext_tree failed (code=%d).", (int)st);
                ProElementFree(&int_parts);
                int_parts = NULL;
            }
        }
        if (st == PRO_TK_NO_ERROR) {
            ProElempath ipath = NULL;
            ProElempathItem pitem;
            pitem.type = PRO_ELEM_PATH_ITEM_TYPE_ID;
            pitem.path_item.elem_id = PRO_E_INT_PARTS;
            st = ProElempathAlloc(&ipath);
            if (st == PRO_TK_NO_ERROR) st = ProElempathDataSet(ipath, &pitem, 1);
            if (st == PRO_TK_NO_ERROR) {
                ProBoolean is_arr = PRO_B_FALSE, is_cmp = PRO_B_FALSE;
                ProError st_arr = ProElementIsArray(ext_tree, ipath, &is_arr);
                ProError st_cmp = ProElementIsCompound(ext_tree, ipath, &is_cmp);
                int n_intr = 0;
                ProArraySizeGet((ProArray)intr_arr, &n_intr);
                ProError st_set = ProElementArraySet(ext_tree, ipath, intr_arr);
                if (st_set != PRO_TK_NO_ERROR) {
                    ProError st_ch = ProElementChildrenSet(ext_tree, ipath, intr_arr, n_intr);
                    if (st_ch == PRO_TK_NO_ERROR) {
                        st = PRO_TK_NO_ERROR;
                    } else {
                        ProError st_add = PRO_TK_NO_ERROR;
                        for (int k = 0; k < n_intr && st_add == PRO_TK_NO_ERROR; ++k) {
                            st_add = ProElemtreeElementAdd(ext_tree, ipath, intr_arr[k]);
                        }
                        if (st_add == PRO_TK_NO_ERROR) {
                            st = PRO_TK_NO_ERROR;
                        } else {
                            st = st_set;
                            snprintf(sec_diag, sizeof(sec_diag),
                                     "PRO_E_INT_PARTS populate failed: is_arr=%d(%d) is_cmp=%d(%d) n=%d arrSet=%d chSet=%d pathAdd=%d",
                                     (int)is_arr, (int)st_arr, (int)is_cmp, (int)st_cmp, n_intr,
                                     (int)st_set, (int)st_ch, (int)st_add);
                        }
                    }
                }
            }
            if (ipath) ProElempathFree(&ipath);
        }
        if (intr_arr) ProArrayFree((ProArray *)&intr_arr);
    }

    memset(&errors, 0, sizeof(errors));
    if (st == PRO_TK_NO_ERROR) {
        st = redefine_feature_with_opts(&feat, ext_tree, PRO_FEAT_CR_NO_OPTS, &errors);
    }

    if (allocated_section && section) ProSectionFree(&section);
    ProFeatureElemtreeFree(&feat, ext_tree);

    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, feat.id);
        emit_error_ex("assembly_cutout_create", st, 0,
                      sec_diag[0] ? sec_diag : "Failed to create assembly cutout feature.",
                      &errors, feat.id, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &feat, len_to_mm, vol_before, 0, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "depth_type", &first); jb_str(&out, depth_type_str);
    if (depth_mode != 2) {
        jb_key(&out, "depth_mm", &first); jb_double(&out, depth_mm);
    }
    jb_key(&out, "visible_in_parts", &first); jb_bool(&out, visible_in_parts);
    jb_key(&out, "intersection_mode", &first); jb_str(&out, explicit_comp_count > 0 ? "explicit" : "auto");
    jb_key(&out, "explicit_component_count", &first); jb_int(&out, explicit_comp_count);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* Internal/helper assembly creator so E2E verification & workflows can assemble loaded session parts natively */
static void op_assembly_create(const jval_t *req)
{
    const char *name_utf8 = NULL;
    if (!jobj_get_string(req, "name", &name_utf8)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "assembly_create requires name.");
        return;
    }
    ProMdlName stem;
    ProMdlType mtype = PRO_MDL_ASSEMBLY;
    if (!parse_model_spec(name_utf8, stem, &mtype) || wcslen(stem) > 31) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid assembly name.");
        return;
    }
    int display = 1;
    int create_datums = 1;
    jobj_get_bool(req, "display", &display);
    jobj_get_bool(req, "create_default_datums", &create_datums);
    const char *units = "mmns";
    jobj_get_string(req, "units", &units);

    ProSolid assem = NULL;
    ProError st = ProSolidMdlnameCreate(stem, PRO_MDLFILE_ASSEMBLY, &assem);
    if (st != PRO_TK_NO_ERROR || !assem) {
        emit_error("part_create", st, 0, "ProSolidMdlnameCreate failed for assembly.");
        return;
    }

    if (_stricmp(units, "mmns") == 0 || _stricmp(units, "mm") == 0)
        switch_part_to_mmns((ProMdl)assem);

    if (create_datums) {
        ProModelitem p_right, p_top, p_front;
        if (!find_datum_plane_by_name(assem, "ASM_RIGHT", &p_right) &&
            !find_datum_plane_by_name(assem, "RIGHT", &p_right))
            create_default_datum_plane(assem, PRO_DTMPLN_DEF_X, L"ASM_RIGHT");
        if (!find_datum_plane_by_name(assem, "ASM_TOP", &p_top) &&
            !find_datum_plane_by_name(assem, "TOP", &p_top))
            create_default_datum_plane(assem, PRO_DTMPLN_DEF_Y, L"ASM_TOP");
        if (!find_datum_plane_by_name(assem, "ASM_FRONT", &p_front) &&
            !find_datum_plane_by_name(assem, "FRONT", &p_front))
            create_default_datum_plane(assem, PRO_DTMPLN_DEF_Z, L"ASM_FRONT");
        if (find_datum_plane_by_name(assem, "ASM_RIGHT", &p_right) &&
            find_datum_plane_by_name(assem, "ASM_TOP", &p_top) &&
            find_datum_plane_by_name(assem, "ASM_FRONT", &p_front)) {
            create_default_csys_from_planes(assem, &p_right, &p_top, &p_front, L"ASM_DEF_CSYS");
        }
    }

    double len_to_mm = 1.0;
    char unit_name[64] = {0};
    get_length_unit_to_mm((ProMdl)assem, &len_to_mm, unit_name, sizeof(unit_name));
    double inv = (len_to_mm > 1e-12) ? (1.0 / len_to_mm) : 1.0;

    jbuf_t jb_cids;
    jb_init(&jb_cids);
    int first_cid = 1;
    const jval_t *comps = jobj_get(req, "components");
    if (comps && comps->type == J_ARRAY) {
        for (size_t i = 0; i < comps->u.array.count; ++i) {
            const jval_t *c = comps->u.array.items[i];
            const char *cname = NULL;
            double tx = 0.0, ty = 0.0, tz = 0.0;
            if (c && c->type == J_STRING) {
                cname = c->u.string;
            } else if (c && c->type == J_OBJECT) {
                jobj_get_string(c, "model", &cname);
                const jval_t *off = jobj_get(c, "offset_mm");
                if (off && off->type == J_ARRAY && off->u.array.count == 3) {
                    if (off->u.array.items[0]->type == J_NUMBER) tx = off->u.array.items[0]->u.number * inv;
                    if (off->u.array.items[1]->type == J_NUMBER) ty = off->u.array.items[1]->u.number * inv;
                    if (off->u.array.items[2]->type == J_NUMBER) tz = off->u.array.items[2]->u.number * inv;
                }
            }
            if (!cname) continue;
            ProMdlName cstem;
            ProMdlType cmtype = PRO_MDL_PART;
            if (!parse_model_spec(cname, cstem, &cmtype)) continue;
            ProMdl cmdl = NULL;
            if (ProMdlnameInit(cstem, (ProMdlfileType)cmtype, &cmdl) != PRO_TK_NO_ERROR || !cmdl) {
                emit_error("model", PRO_TK_E_NOT_FOUND, 0, "Component model is not loaded in session.");
                jb_free(&jb_cids);
                return;
            }
            ProMatrix pos = {
                {1.0, 0.0, 0.0, 0.0},
                {0.0, 1.0, 0.0, 0.0},
                {0.0, 0.0, 1.0, 0.0},
                {tx,  ty,  tz,  1.0}
            };
            ProAsmcomp comp_feat;
            memset(&comp_feat, 0, sizeof(comp_feat));
            st = ProAsmcompAssemble((ProAssembly)assem, (ProSolid)cmdl, pos, &comp_feat);
            if (st != PRO_TK_NO_ERROR) {
                emit_error("part_create", st, 0, "ProAsmcompAssemble failed.");
                jb_free(&jb_cids);
                return;
            }
            if (!first_cid) jb_char(&jb_cids, ',');
            first_cid = 0;
            jb_int(&jb_cids, comp_feat.id);
        }
    }

    ProSolidRegenerate(assem, PRO_REGEN_NO_RESOLVE_MODE);
    if (display) ProMdlDisplay((ProMdl)assem);

    double vol_mm3 = 0.0;
    read_solid_volume_mm3(assem, len_to_mm, &vol_mm3, NULL, NULL);

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)assem, PRO_MDL_ASSEMBLY, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    jb_key(&out, "model", &first); jb_str(&out, model_name);
    jb_key(&out, "length_unit", &first); jb_str(&out, unit_name);
    jb_key(&out, "volume_mm3", &first); jb_double(&out, vol_mm3);
    jb_key(&out, "component_ids", &first); jb_char(&out, '['); jb_raw(&out, jb_cids.data); jb_char(&out, ']');
    jb_key(&out, "created", &first); jb_bool(&out, 1);
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
    jb_free(&jb_cids);
}

/* ========================================================================= */
/*                    P2 OP 11: helical_sweep_feature                        */
/* ========================================================================= */

typedef struct {
    ProSolid solid;
    const char *target_name;
    int found;
    ProModelitem item;
} find_csys_by_name_ctx_t;

static ProError find_csys_by_name_visit(ProCsys csys, ProError status, ProAppData app_data)
{
    (void)status;
    find_csys_by_name_ctx_t *ctx = (find_csys_by_name_ctx_t *)app_data;
    int cid = -1;
    if (ProCsysIdGet(csys, &cid) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    ProModelitem item;
    if (ProModelitemInit((ProMdl)ctx->solid, cid, PRO_CSYS, &item) != PRO_TK_NO_ERROR)
        return PRO_TK_NO_ERROR;
    if (!ctx->target_name || !*ctx->target_name) {
        ctx->item = item;
        ctx->found = 1;
        return PRO_TK_E_FOUND;
    }
    ProName wname = {0};
    char utf8[PRO_NAME_SIZE * 4] = {0};
    if (ProModelitemNameGet(&item, wname) == PRO_TK_NO_ERROR) {
        wide_to_utf8(wname, utf8, sizeof(utf8));
        if (_stricmp(utf8, ctx->target_name) == 0) {
            ctx->item = item;
            ctx->found = 1;
            return PRO_TK_E_FOUND;
        }
    }
    return PRO_TK_NO_ERROR;
}

typedef struct {
    ProSolid solid;
    double target_dir[3];
    int found;
    ProModelitem item;
} find_plane_by_normal_ctx_t;

static ProError find_plane_by_normal_visit(ProFeature *feat, ProError status, ProAppData app_data)
{
    (void)status;
    find_plane_by_normal_ctx_t *ctx = (find_plane_by_normal_ctx_t *)app_data;
    ProFeattype ftype = PRO_FEAT_FIRST_FEAT;
    if (ProFeatureTypeGet(feat, &ftype) != PRO_TK_NO_ERROR || ftype != PRO_FEAT_DATUM)
        return PRO_TK_NO_ERROR;
    ProFeatStatus fst = PRO_FEAT_INVALID;
    if (ProFeatureStatusGet(feat, &fst) != PRO_TK_NO_ERROR || fst != PRO_FEAT_ACTIVE)
        return PRO_TK_NO_ERROR;
    ProModelitem sitem;
    if (!get_feature_first_geom(feat, PRO_SURFACE, &sitem))
        return PRO_TK_NO_ERROR;
    double o[3], e1[3], e2[3], n[3];
    if (!get_plane_frame(ctx->solid, &sitem, o, e1, e2, n))
        return PRO_TK_NO_ERROR;
    double dot = fabs(n[0] * ctx->target_dir[0] + n[1] * ctx->target_dir[1] + n[2] * ctx->target_dir[2]);
    if (dot > 0.999) {
        ctx->item = sitem;
        ctx->found = 1;
        return PRO_TK_E_FOUND;
    }
    return PRO_TK_NO_ERROR;
}

static ProError upsert_model_real_param(ProSolid solid, const wchar_t *wname, double value)
{
    ProModelitem owner;
    ProError st = ProMdlToModelitem((ProMdl)solid, &owner);
    if (st != PRO_TK_NO_ERROR)
        return st;
    ProParamvalue pv;
    memset(&pv, 0, sizeof(pv));
    pv.type = PRO_PARAM_DOUBLE;
    pv.value.d_val = value;
    ProParameter param;
    memset(&param, 0, sizeof(param));
    if (ProParameterInit(&owner, (wchar_t *)wname, &param) == PRO_TK_NO_ERROR) {
        return ProParameterValueWithUnitsSet(&param, &pv, NULL);
    }
    return ProParameterWithUnitsCreate(&owner, (wchar_t *)wname, &pv, NULL, &param);
}

static int model_param_exists(ProSolid solid, const wchar_t *wname)
{
    ProModelitem owner;
    if (ProMdlToModelitem((ProMdl)solid, &owner) != PRO_TK_NO_ERROR)
        return 0;
    ProParameter param;
    memset(&param, 0, sizeof(param));
    return ProParameterInit(&owner, (wchar_t *)wname, &param) == PRO_TK_NO_ERROR;
}

static void sanitize_param_prefix(const char *src, char *dst, size_t cap)
{
    size_t j = 0;
    if (src) {
        for (size_t i = 0; src[i] && j + 1 < cap; ++i) {
            unsigned char c = (unsigned char)src[i];
            if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_') {
                if (j == 0 && (c >= '0' && c <= '9'))
                    dst[j++] = 'H';
                if (j + 1 < cap)
                    dst[j++] = (char)toupper(c);
            } else if (c == '-' && j > 0 && dst[j - 1] != '_') {
                dst[j++] = '_';
            }
        }
    }
    while (j > 0 && dst[j - 1] == '_')
        --j;
    if (j == 0) {
        strncpy_s(dst, cap, "HELIX", _TRUNCATE);
    } else {
        dst[j] = '\0';
    }
}

static ProError build_single_curve_collection(const ProModelitem *curve_item, ProCollection *coll_out)
{
    *coll_out = NULL;
    ProCollection coll = NULL;
    ProCrvcollinstr instr = NULL;
    ProSelection sel = NULL;
    ProReference ref = NULL;

    ProError st = ProCrvcollectionAlloc(&coll);
    if (st == PRO_TK_NO_ERROR) st = ProCrvcollinstrAlloc(PRO_CURVCOLL_ADD_ONE_INSTR, &instr);
    if (st == PRO_TK_NO_ERROR) st = ProSelectionAlloc(NULL, (ProModelitem *)curve_item, &sel);
    if (st == PRO_TK_NO_ERROR) st = ProSelectionToReference(sel, &ref);
    if (st == PRO_TK_NO_ERROR) st = ProCrvcollinstrReferenceAdd(instr, ref);
    if (st == PRO_TK_NO_ERROR) st = ProCrvcollectionInstructionAdd(coll, instr);

    if (ref) ProReferenceFree(ref);
    if (sel) ProSelectionFree(&sel);
    if (instr) ProCrvcollinstrFree(instr);
    if (st != PRO_TK_NO_ERROR && coll) {
        ProCollectionFree(&coll);
        coll = NULL;
    }
    *coll_out = coll;
    return st;
}

static void op_helical_sweep_feature(const jval_t *req)
{
    ProSolid solid = NULL;
    ProMdlType mtype = PRO_MDL_PART;
    ProError st = resolve_solid(req, &solid, &mtype, 1);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("model", st, 0, "Target part is not loaded in the attached Creo session.");
        return;
    }

    const char *mode_str = NULL;
    if (!jobj_get_string(req, "mode", &mode_str) ||
        (strcmp(mode_str, "protrusion") != 0 && strcmp(mode_str, "cut") != 0)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "helical_sweep_feature requires mode = 'protrusion' or 'cut'.");
        return;
    }
    int is_cut = (strcmp(mode_str, "cut") == 0);

    double radius_mm = 0.0, pitch_mm = 0.0, length_mm = 0.0;
    if (!jobj_get_double(req, "radius_mm", &radius_mm) || radius_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "helical_sweep_feature requires radius_mm > 0.");
        return;
    }
    if (!jobj_get_double(req, "pitch_mm", &pitch_mm) || pitch_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "helical_sweep_feature requires pitch_mm > 0.");
        return;
    }
    if (!jobj_get_double(req, "length_mm", &length_mm) || length_mm <= 1e-6) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "helical_sweep_feature requires length_mm > 0.");
        return;
    }

    double end_radius_mm = radius_mm;
    if (jobj_get_double(req, "end_radius_mm", &end_radius_mm)) {
        if (end_radius_mm <= 1e-6) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "end_radius_mm must be positive.");
            return;
        }
    }
    double z_start_mm = 0.0;
    jobj_get_double(req, "z_start_mm", &z_start_mm);
    double start_angle_deg = 0.0;
    jobj_get_double(req, "start_angle_deg", &start_angle_deg);

    int right_handed = 1;
    jobj_get_bool(req, "right_handed", &right_handed);
    int parametric = 1;
    jobj_get_bool(req, "parametric", &parametric);
    int new_body = 0;
    jobj_get_bool(req, "new_body", &new_body);
    int body_id = -1;
    int has_body_id = jobj_get_int(req, "body_id", &body_id) && body_id >= 0;

    const char *orient_str = "constant_axial";
    jobj_get_string(req, "section_orientation", &orient_str);
    int use_pivot = 1;
    if (strcmp(orient_str, "constant_axial") == 0) {
        use_pivot = 1;
    } else if (strcmp(orient_str, "normal_to_trajectory") == 0) {
        use_pivot = 0;
    } else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0,
                   "section_orientation must be 'constant_axial' or 'normal_to_trajectory'.");
        return;
    }

    const char *feat_name_utf8 = NULL;
    wchar_t feat_name_w[PRO_NAME_SIZE] = {0};
    int has_name = 0;
    if (jobj_get_string(req, "name", &feat_name_utf8)) {
        if (!valid_feature_name_utf8(feat_name_utf8, feat_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid sweep feature name.");
            return;
        }
        has_name = 1;
    }

    const char *curve_name_utf8 = NULL;
    wchar_t curve_name_w[PRO_NAME_SIZE] = {0};
    int has_curve_name = 0;
    if (jobj_get_string(req, "curve_name", &curve_name_utf8)) {
        if (!valid_feature_name_utf8(curve_name_utf8, curve_name_w, PRO_NAME_SIZE)) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "Invalid curve_name.");
            return;
        }
        has_curve_name = 1;
    }

    double len_to_mm = 1.0;
    get_length_unit_to_mm((ProMdl)solid, &len_to_mm, NULL, 0);
    double inv = (len_to_mm > 1e-12) ? (1.0 / len_to_mm) : 1.0;

    parsed_section_t sec_spec;
    const char *sec_err = "Invalid section.";
    if (!parse_section_spec(jobj_get(req, "section"), len_to_mm, &sec_spec, &sec_err)) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, sec_err);
        return;
    }

    ProSectionShape pre_shape = PRO_SECSHAPE_EMPTY;
    char sec_diag[768] = {0};
    st = prevalidate_section_2d(&sec_spec, &pre_shape, sec_diag, sizeof(sec_diag));
    if (st != PRO_TK_NO_ERROR) {
        emit_error("section", st, 0, sec_diag[0] ? sec_diag : "2D section failed closure/solve validation.");
        return;
    }

    /* Resolve reference CSYS (whose +Z is the helix axis) */
    ProModelitem csys_item;
    memset(&csys_item, 0, sizeof(csys_item));
    int csys_id = -1;
    const char *csys_name = NULL;
    if (jobj_get_int(req, "csys_id", &csys_id) && csys_id >= 0) {
        st = ProModelitemInit((ProMdl)solid, csys_id, PRO_CSYS, &csys_item);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve csys_id.");
            return;
        }
    } else {
        jobj_get_string(req, "csys_name", &csys_name);
        find_csys_by_name_ctx_t cctx;
        memset(&cctx, 0, sizeof(cctx));
        cctx.solid = solid;
        cctx.target_name = csys_name;
        ProSolidCsysVisit(solid, find_csys_by_name_visit, NULL, &cctx);
        if (!cctx.found) {
            emit_error("reference", PRO_TK_E_NOT_FOUND, 0,
                       csys_name ? "Could not resolve csys_name in part."
                                 : "Part has no datum coordinate system (CSYS) for helical trajectory.");
            return;
        }
        csys_item = cctx.item;
    }

    double csys_origin[3] = {0.0, 0.0, 0.0};
    double csys_x[3] = {1.0, 0.0, 0.0};
    double csys_y[3] = {0.0, 1.0, 0.0};
    double csys_z[3] = {0.0, 0.0, 1.0};
    {
        ProCsys csys_h = NULL;
        ProGeomitemdata *gdata = NULL;
        if (ProCsysInit((ProMdl)solid, csys_item.id, &csys_h) == PRO_TK_NO_ERROR &&
            ProCsysDataGet(csys_h, &gdata) == PRO_TK_NO_ERROR && gdata) {
            ProCsysdata *cdata = PRO_CSYS_DATA(gdata);
            if (cdata) {
                memcpy(csys_origin, cdata->origin, sizeof(csys_origin));
                memcpy(csys_x, cdata->x_vector, sizeof(csys_x));
                memcpy(csys_y, cdata->y_vector, sizeof(csys_y));
                memcpy(csys_z, cdata->z_vector, sizeof(csys_z));
            }
            ProGeomitemdataFree(&gdata);
        }
    }

    /* Resolve helix axis (origin + unit direction w in part coordinates):
     * Priority: 1) axis_ref (datum axis / cylinder feature axis), 2) axis_direction (+ optional axis_origin_mm),
     *           3) csys Z axis. */
    double axis_origin[3] = {csys_origin[0], csys_origin[1], csys_origin[2]};
    double axis_w[3] = {csys_z[0], csys_z[1], csys_z[2]};
    int has_axis_item = 0;
    ProModelitem axis_item;
    memset(&axis_item, 0, sizeof(axis_item));
    const jval_t *axis_ref_val = jobj_get(req, "axis_ref");
    const jval_t *axis_dir_val = jobj_get(req, "axis_direction");
    const jval_t *axis_orig_val = jobj_get(req, "axis_origin_mm");
    if (axis_ref_val && axis_ref_val->type != J_NULL) {
        st = resolve_axis_ref(solid, axis_ref_val, &axis_item);
        if (st != PRO_TK_NO_ERROR) {
            emit_error("reference", st, 0, "Could not resolve axis_ref for helical_sweep_feature.");
            return;
        }
        ProAxis axis_h = NULL;
        ProGeomitemdata *adata = NULL;
        int got_axis_geom = 0;
        if (ProAxisInit((ProMdl)solid, axis_item.id, &axis_h) == PRO_TK_NO_ERROR &&
            ProAxisDataGet(axis_h, &adata) == PRO_TK_NO_ERROR && adata) {
            ProCurvedata *cdata = PRO_CURVE_DATA(adata);
            if (cdata && cdata->line.type == PRO_ENT_LINE) {
                double p1[3], p2[3];
                memcpy(p1, cdata->line.end1, sizeof(p1));
                memcpy(p2, cdata->line.end2, sizeof(p2));
                double dx = p2[0] - p1[0], dy = p2[1] - p1[1], dz = p2[2] - p1[2];
                double norm = sqrt(dx * dx + dy * dy + dz * dz);
                if (norm > 1e-12) {
                    axis_w[0] = dx / norm;
                    axis_w[1] = dy / norm;
                    axis_w[2] = dz / norm;
                    /* Project csys_origin onto the axis line so z_start_mm = 0 aligns cleanly with origin plane */
                    double to_c[3] = {
                        csys_origin[0] - p1[0],
                        csys_origin[1] - p1[1],
                        csys_origin[2] - p1[2]
                    };
                    double proj = to_c[0] * axis_w[0] + to_c[1] * axis_w[1] + to_c[2] * axis_w[2];
                    axis_origin[0] = p1[0] + proj * axis_w[0];
                    axis_origin[1] = p1[1] + proj * axis_w[1];
                    axis_origin[2] = p1[2] + proj * axis_w[2];
                    got_axis_geom = 1;
                }
            }
            ProGeomitemdataFree(&adata);
        }
        if (!got_axis_geom) {
            emit_error("reference", PRO_TK_INVALID_TYPE, 0, "Resolved axis_ref did not provide a linear axis geometry.");
            return;
        }
        has_axis_item = 1;
    } else if (axis_dir_val && axis_dir_val->type != J_NULL) {
        if (axis_dir_val->type != J_ARRAY || axis_dir_val->u.array.count != 3 ||
            !jval_as_double(axis_dir_val->u.array.items[0], &axis_w[0]) ||
            !jval_as_double(axis_dir_val->u.array.items[1], &axis_w[1]) ||
            !jval_as_double(axis_dir_val->u.array.items[2], &axis_w[2])) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis_direction must be a 3-element numeric vector [dx, dy, dz].");
            return;
        }
        double norm = sqrt(axis_w[0] * axis_w[0] + axis_w[1] * axis_w[1] + axis_w[2] * axis_w[2]);
        if (norm < 1e-9) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis_direction must be nonzero.");
            return;
        }
        axis_w[0] /= norm; axis_w[1] /= norm; axis_w[2] /= norm;
    }

    if (axis_orig_val && axis_orig_val->type != J_NULL) {
        double orig_mm[3] = {0.0, 0.0, 0.0};
        if (axis_orig_val->type != J_ARRAY || axis_orig_val->u.array.count != 3 ||
            !jval_as_double(axis_orig_val->u.array.items[0], &orig_mm[0]) ||
            !jval_as_double(axis_orig_val->u.array.items[1], &orig_mm[1]) ||
            !jval_as_double(axis_orig_val->u.array.items[2], &orig_mm[2])) {
            emit_error("input", PRO_TK_BAD_INPUTS, 0, "axis_origin_mm must be a 3-element numeric vector [x, y, z].");
            return;
        }
        axis_origin[0] = orig_mm[0] * inv;
        axis_origin[1] = orig_mm[1] * inv;
        axis_origin[2] = orig_mm[2] * inv;
    }

    int reverse_axis = 0;
    jobj_get_bool(req, "reverse_axis", &reverse_axis);
    if (reverse_axis) {
        axis_w[0] = -axis_w[0];
        axis_w[1] = -axis_w[1];
        axis_w[2] = -axis_w[2];
    }

    /* Build right-handed orthonormal triad (u, v, w) in part coordinates */
    double ref_vec[3] = {1.0, 0.0, 0.0};
    if (fabs(axis_w[0] * ref_vec[0] + axis_w[1] * ref_vec[1] + axis_w[2] * ref_vec[2]) > 0.9) {
        ref_vec[0] = 0.0; ref_vec[1] = 1.0; ref_vec[2] = 0.0;
    }
    double dot_rw = ref_vec[0] * axis_w[0] + ref_vec[1] * axis_w[1] + ref_vec[2] * axis_w[2];
    double axis_u[3] = {
        ref_vec[0] - dot_rw * axis_w[0],
        ref_vec[1] - dot_rw * axis_w[1],
        ref_vec[2] - dot_rw * axis_w[2]
    };
    double unorm = sqrt(axis_u[0] * axis_u[0] + axis_u[1] * axis_u[1] + axis_u[2] * axis_u[2]);
    axis_u[0] /= unorm; axis_u[1] /= unorm; axis_u[2] /= unorm;
    double axis_v[3] = {
        axis_w[1] * axis_u[2] - axis_w[2] * axis_u[1],
        axis_w[2] * axis_u[0] - axis_w[0] * axis_u[2],
        axis_w[0] * axis_u[1] - axis_w[1] * axis_u[0]
    };

    /* Transform (axis_origin - csys_origin, u, v, w) into csys_item local coordinates */
    double d_orig[3] = {
        axis_origin[0] - csys_origin[0],
        axis_origin[1] - csys_origin[1],
        axis_origin[2] - csys_origin[2]
    };
    double lo[3] = {
        d_orig[0] * csys_x[0] + d_orig[1] * csys_x[1] + d_orig[2] * csys_x[2],
        d_orig[0] * csys_y[0] + d_orig[1] * csys_y[1] + d_orig[2] * csys_y[2],
        d_orig[0] * csys_z[0] + d_orig[1] * csys_z[1] + d_orig[2] * csys_z[2]
    };
    double lu[3] = {
        axis_u[0] * csys_x[0] + axis_u[1] * csys_x[1] + axis_u[2] * csys_x[2],
        axis_u[0] * csys_y[0] + axis_u[1] * csys_y[1] + axis_u[2] * csys_y[2],
        axis_u[0] * csys_z[0] + axis_u[1] * csys_z[1] + axis_u[2] * csys_z[2]
    };
    double lv[3] = {
        axis_v[0] * csys_x[0] + axis_v[1] * csys_x[1] + axis_v[2] * csys_x[2],
        axis_v[0] * csys_y[0] + axis_v[1] * csys_y[1] + axis_v[2] * csys_y[2],
        axis_v[0] * csys_z[0] + axis_v[1] * csys_z[1] + axis_v[2] * csys_z[2]
    };
    double lw[3] = {
        axis_w[0] * csys_x[0] + axis_w[1] * csys_x[1] + axis_w[2] * csys_x[2],
        axis_w[0] * csys_y[0] + axis_w[1] * csys_y[1] + axis_w[2] * csys_y[2],
        axis_w[0] * csys_z[0] + axis_w[1] * csys_z[1] + axis_w[2] * csys_z[2]
    };

    /* Resolve pivot direction reference when section_orientation = constant_axial */
    ProModelitem pivot_item;
    memset(&pivot_item, 0, sizeof(pivot_item));
    if (use_pivot) {
        const jval_t *pivot_val = jobj_get(req, "pivot_ref");
        if (pivot_val && pivot_val->type != J_NULL) {
            st = resolve_direction_ref(solid, pivot_val, &pivot_item);
            if (st != PRO_TK_NO_ERROR) {
                emit_error("reference", st, 0, "Could not resolve pivot_ref for constant_axial orientation.");
                return;
            }
        } else if (has_axis_item) {
            pivot_item = axis_item;
        } else {
            find_plane_by_normal_ctx_t pctx;
            memset(&pctx, 0, sizeof(pctx));
            pctx.solid = solid;
            memcpy(pctx.target_dir, axis_w, sizeof(axis_w));
            ProSolidFeatVisit(solid, find_plane_by_normal_visit, NULL, &pctx);
            if (!pctx.found) {
                emit_error("reference", PRO_TK_E_NOT_FOUND, 0,
                           "Could not auto-find a datum plane perpendicular to the helix axis; supply pivot_ref, axis_ref, or use section_orientation = 'normal_to_trajectory'.");
                return;
            }
            pivot_item = pctx.item;
        }
    }

    double vol_before = 0.0;
    st = read_solid_volume_mm3(solid, len_to_mm, &vol_before, NULL, NULL);
    if (st != PRO_TK_NO_ERROR) {
        emit_error("preflight", st, 0, "Could not read solid volume before helical sweep.");
        return;
    }

    /* Create or update driving native Creo parameters when parametric = true */
    int is_tapered = (fabs(end_radius_mm - radius_mm) > 1e-6);
    int has_z0 = (fabs(z_start_mm) > 1e-6);
    char pitch_param_a[PRO_NAME_SIZE] = {0};
    char len_param_a[PRO_NAME_SIZE] = {0};
    char r0_param_a[PRO_NAME_SIZE] = {0};
    char r1_param_a[PRO_NAME_SIZE] = {0};
    char z0_param_a[PRO_NAME_SIZE] = {0};

    if (parametric) {
        const char *explicit_pitch = NULL;
        char prefix[24] = {0};
        if (jobj_get_string(req, "pitch_param", &explicit_pitch) && *explicit_pitch) {
            sanitize_param_prefix(explicit_pitch, pitch_param_a, sizeof(pitch_param_a));
            size_t plen = strlen(pitch_param_a);
            if (plen > 6 && strcmp(pitch_param_a + plen - 6, "_PITCH") == 0) {
                size_t base_len = plen - 6;
                if (base_len >= sizeof(prefix)) base_len = sizeof(prefix) - 1;
                memcpy(prefix, pitch_param_a, base_len);
                prefix[base_len] = '\0';
            } else {
                sanitize_param_prefix(has_name ? feat_name_utf8 : pitch_param_a, prefix, sizeof(prefix));
            }
        } else if (has_name) {
            sanitize_param_prefix(feat_name_utf8, prefix, 20);
            _snprintf_s(pitch_param_a, sizeof(pitch_param_a), _TRUNCATE, "%s_PITCH", prefix);
        } else {
            for (int idx = 1; idx <= 99; ++idx) {
                _snprintf_s(prefix, sizeof(prefix), _TRUNCATE, "HELIX%d", idx);
                _snprintf_s(pitch_param_a, sizeof(pitch_param_a), _TRUNCATE, "%s_PITCH", prefix);
                wchar_t wchk[PRO_NAME_SIZE] = {0};
                utf8_to_wide(pitch_param_a, wchk, PRO_NAME_SIZE);
                if (!model_param_exists(solid, wchk))
                    break;
            }
        }
        _snprintf_s(len_param_a, sizeof(len_param_a), _TRUNCATE, "%.20s_LEN", prefix);
        _snprintf_s(r0_param_a, sizeof(r0_param_a), _TRUNCATE, "%.20s_R0", prefix);
        if (is_tapered)
            _snprintf_s(r1_param_a, sizeof(r1_param_a), _TRUNCATE, "%.20s_R1", prefix);
        if (has_z0)
            _snprintf_s(z0_param_a, sizeof(z0_param_a), _TRUNCATE, "%.20s_Z0", prefix);

        wchar_t wp[PRO_NAME_SIZE] = {0};
        utf8_to_wide(pitch_param_a, wp, PRO_NAME_SIZE);
        st = upsert_model_real_param(solid, wp, pitch_mm * inv);
        if (st == PRO_TK_NO_ERROR) {
            utf8_to_wide(len_param_a, wp, PRO_NAME_SIZE);
            st = upsert_model_real_param(solid, wp, length_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR) {
            utf8_to_wide(r0_param_a, wp, PRO_NAME_SIZE);
            st = upsert_model_real_param(solid, wp, radius_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR && is_tapered) {
            utf8_to_wide(r1_param_a, wp, PRO_NAME_SIZE);
            st = upsert_model_real_param(solid, wp, end_radius_mm * inv);
        }
        if (st == PRO_TK_NO_ERROR && has_z0) {
            utf8_to_wide(z0_param_a, wp, PRO_NAME_SIZE);
            st = upsert_model_real_param(solid, wp, z_start_mm * inv);
        }
        if (st != PRO_TK_NO_ERROR) {
            emit_error("helical_sweep_param", st, 0, "Failed to create or update parametric helix parameters.");
            return;
        }
    }

    /* Step 1: Create native Cartesian Equation Helical Datum Curve relative to csys_item
     * so ANY helix axis (X, Y, Z, datum axis, or tilted 3D axis) works regardless of CSYS orientation. */
    char eq_utf8[2048] = {0};
    const char *sign_op = right_handed ? "+" : "-";
    char rad_expr[192] = {0};
    char ang_expr[192] = {0};
    char ax_expr[192] = {0};
    if (parametric) {
        if (is_tapered) {
            _snprintf_s(rad_expr, sizeof(rad_expr), _TRUNCATE, "(%s + t * (%s - %s))", r0_param_a, r1_param_a, r0_param_a);
        } else {
            _snprintf_s(rad_expr, sizeof(rad_expr), _TRUNCATE, "%s", r0_param_a);
        }
        _snprintf_s(ang_expr, sizeof(ang_expr), _TRUNCATE, "(%.6f %s t * 360 * (%s / %s))",
                    start_angle_deg, sign_op, len_param_a, pitch_param_a);
        if (has_z0) {
            _snprintf_s(ax_expr, sizeof(ax_expr), _TRUNCATE, "(%s + t * %s)", z0_param_a, len_param_a);
        } else {
            _snprintf_s(ax_expr, sizeof(ax_expr), _TRUNCATE, "(t * %s)", len_param_a);
        }
    } else {
        double r0_u = radius_mm * inv;
        double r1_u = end_radius_mm * inv;
        double z0_u = z_start_mm * inv;
        double len_u = length_mm * inv;
        double turns = length_mm / pitch_mm;
        if (is_tapered) {
            _snprintf_s(rad_expr, sizeof(rad_expr), _TRUNCATE, "(%.8f + t * (%.8f))", r0_u, r1_u - r0_u);
        } else {
            _snprintf_s(rad_expr, sizeof(rad_expr), _TRUNCATE, "%.8f", r0_u);
        }
        _snprintf_s(ang_expr, sizeof(ang_expr), _TRUNCATE, "(%.6f %s t * %.8f)",
                    start_angle_deg, sign_op, 360.0 * turns);
        if (has_z0) {
            _snprintf_s(ax_expr, sizeof(ax_expr), _TRUNCATE, "(%.8f + t * %.8f)", z0_u, len_u);
        } else {
            _snprintf_s(ax_expr, sizeof(ax_expr), _TRUNCATE, "(t * %.8f)", len_u);
        }
    }
    _snprintf_s(
        eq_utf8,
        sizeof(eq_utf8),
        _TRUNCATE,
        "ang = %s\n"
        "rad = %s\n"
        "ax = %s\n"
        "x = %.8f + rad * (%.8f * cos(ang) + %.8f * sin(ang)) + %.8f * ax\n"
        "y = %.8f + rad * (%.8f * cos(ang) + %.8f * sin(ang)) + %.8f * ax\n"
        "z = %.8f + rad * (%.8f * cos(ang) + %.8f * sin(ang)) + %.8f * ax",
        ang_expr,
        rad_expr,
        ax_expr,
        lo[0], lu[0], lv[0], lw[0],
        lo[1], lu[1], lv[1], lw[1],
        lo[2], lu[2], lv[2], lw[2]
    );

    wchar_t eq_w[2048] = {0};
    if (!utf8_to_wide(eq_utf8, eq_w, sizeof(eq_w) / sizeof(eq_w[0]))) {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Failed to encode helix equation string.");
        return;
    }

    ProElement crv_tree = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &crv_tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(crv_tree, PRO_E_FEATURE_TYPE, PRO_FEAT_CURVE);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(crv_tree, PRO_E_CURVE_TYPE, PRO_CURVE_TYPE_FROM_EQUATION);
    if (st == PRO_TK_NO_ERROR && has_curve_name) st = elem_add_wstr(crv_tree, PRO_E_STD_FEATURE_NAME, curve_name_w);
    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(crv_tree, PRO_E_CRV_FR_EQ_REF_CSYS, &csys_item);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(crv_tree, PRO_E_CRV_FR_EQ_CSYS_TYPE, PRO_CRV_FR_EQ_CSYS_TYPE_CARTESIAN);
    if (st == PRO_TK_NO_ERROR) st = elem_add_double(crv_tree, PRO_E_CRV_FR_EQ_PARAM_MIN, 0.0);
    if (st == PRO_TK_NO_ERROR) st = elem_add_double(crv_tree, PRO_E_CRV_FR_EQ_PARAM_MAX, 1.0);
    if (st == PRO_TK_NO_ERROR) st = elem_add_wstr(crv_tree, PRO_E_CRV_ENTER_EQUATION, eq_w);

    ProFeature crv_feat;
    memset(&crv_feat, 0, sizeof(crv_feat));
    ProErrorlist errors = {0};
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, crv_tree, PRO_FEAT_CR_NO_OPTS, &crv_feat, &errors);
    }
    if (crv_tree) ProElementFree(&crv_tree);

    if (st != PRO_TK_NO_ERROR) {
        emit_error_ex("helical_sweep_curve", st, 0, "Failed to create helical datum curve from equation.", &errors, -1, NULL, 0);
        return;
    }

    ProModelitem curve_item;
    memset(&curve_item, 0, sizeof(curve_item));
    if (!get_feature_first_geom(&crv_feat, PRO_CURVE, &curve_item)) {
        delete_feature_silent(solid, crv_feat.id);
        emit_error("helical_sweep_curve", PRO_TK_E_NOT_FOUND, 0, "Created helical curve feature has no PRO_CURVE geometry.");
        return;
    }

    /* Step 2: Initialize incomplete Sweep feature along the helical trajectory */
    ProCollection crv_coll = NULL;
    st = build_single_curve_collection(&curve_item, &crv_coll);
    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, crv_feat.id);
        emit_error("helical_sweep_init", st, 0, "Failed to build curve collection for helical sweep trajectory.");
        return;
    }

    ProElement init_tree = NULL, frame_comp = NULL, opt_traj_arr = NULL, opt_traj = NULL,
               sec_sel = NULL, crv_elem = NULL, frame_setup = NULL, pivot_holder = NULL,
               dir_comp = NULL, prof_comp = NULL, swp_sec = NULL;
    st = ProElementAlloc(PRO_E_FEATURE_TREE, &init_tree);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_TYPE, PRO_FEAT_PROTRUSION);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEATURE_FORM, PRO_SWEEP);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_SWEEP_TYPE, PRO_SWEEP_TYPE_MULTI_TRAJ);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_EXT_SURF_CUT_SOLID_TYPE, PRO_SWEEP_FEAT_TYPE_SOLID);
    if (st == PRO_TK_NO_ERROR) {
        st = elem_add_int(init_tree, PRO_E_REMOVE_MATERIAL,
                          is_cut ? PRO_SWEEP_MATERIAL_REMOVE : PRO_SWEEP_MATERIAL_ADD);
    }
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(init_tree, PRO_E_FEAT_FORM_IS_THIN, PRO_SWEEP_FEAT_FORM_NO_THIN);
    if (st == PRO_TK_NO_ERROR && has_name) st = elem_add_wstr(init_tree, PRO_E_STD_FEATURE_NAME, feat_name_w);

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(init_tree, PRO_E_SWEEP_FRAME_COMP, &frame_comp);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(frame_comp, PRO_E_FRM_OPT_TRAJ, &opt_traj_arr);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(opt_traj_arr, PRO_E_OPT_TRAJ, &opt_traj);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(opt_traj, PRO_E_STD_SEC_METHOD, PRO_SEC_SELECT);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(opt_traj, PRO_E_STD_SEC_SELECT, &sec_sel);
    if (st == PRO_TK_NO_ERROR) {
        st = ProElementAlloc(PRO_E_STD_CURVE_COLLECTION_APPL, &crv_elem);
        if (st == PRO_TK_NO_ERROR) st = ProElementCollectionSet(crv_elem, crv_coll);
        if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(sec_sel, NULL, crv_elem);
        if (st != PRO_TK_NO_ERROR && crv_elem) ProElementFree(&crv_elem);
    }

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(frame_comp, PRO_E_FRAME_SETUP, &frame_setup);
    if (st == PRO_TK_NO_ERROR) {
        if (use_pivot) {
            st = elem_add_int(frame_setup, PRO_E_FRM_NORMAL, PRO_FRAME_PIVOT_DIR);
            if (st == PRO_TK_NO_ERROR) st = elem_add_compound(frame_setup, PRO_E_FRM_PIVOT_DIR, &pivot_holder);
            if (st == PRO_TK_NO_ERROR) st = elem_add_compound(pivot_holder, PRO_E_DIRECTION_COMPOUND, &dir_comp);
            if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(dir_comp, PRO_E_DIRECTION_REFERENCE, &pivot_item);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(dir_comp, PRO_E_DIRECTION_FLIP, PRO_DIRECTION_FLIP_ALONG);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(frame_setup, PRO_E_FRM_ORIENT, PRO_FRAME_CONSTANT);
        } else {
            st = elem_add_int(frame_setup, PRO_E_FRM_NORMAL, PRO_FRAME_NORM_ORIGIN);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(frame_setup, PRO_E_FRM_ORIENT, PRO_FRAME_MIN);
            if (st == PRO_TK_NO_ERROR) st = elem_add_int(frame_setup, PRO_E_FRM_USER_X, PRO_FRAME_DEFAULT_START_X);
        }
    }

    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(init_tree, PRO_E_SWEEP_PROF_COMP, &prof_comp);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(prof_comp, PRO_E_SWP_SEC_TYPE, PRO_SWEEP_CONST_SECTION);
    if (st == PRO_TK_NO_ERROR) st = elem_add_compound(prof_comp, PRO_E_SWEEP_SECTION, &swp_sec);
    if (st == PRO_TK_NO_ERROR) st = elem_add_int(swp_sec, PRO_E_STD_SEC_METHOD, PRO_SEC_SKETCH);

    ProFeature sweep_feat;
    memset(&sweep_feat, 0, sizeof(sweep_feat));
    memset(&errors, 0, sizeof(errors));
    if (st == PRO_TK_NO_ERROR) {
        st = create_feature_with_opts(solid, init_tree, PRO_FEAT_CR_INCOMPLETE_FEAT, &sweep_feat, &errors);
    }
    if (init_tree) ProElementFree(&init_tree);
    if (crv_coll) ProCollectionFree(&crv_coll);

    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, crv_feat.id);
        emit_error_ex("helical_sweep_init", st, 0, "Failed to initialize incomplete sweep along helical curve.", &errors, -1, NULL, 0);
        return;
    }

    /* Step 3: Extract sweep tree, populate 2D cross-section, set body & material side, redefine */
    ProElement ext_tree = NULL;
    st = ProFeatureElemtreeExtract(&sweep_feat, NULL, PRO_FEAT_EXTRACT_NO_OPTS, &ext_tree);
    if (st != PRO_TK_NO_ERROR || !ext_tree) {
        delete_feature_silent(solid, sweep_feat.id);
        delete_feature_silent(solid, crv_feat.id);
        emit_error("helical_sweep_extract", st, 0, "Failed to extract element tree for incomplete helical sweep.");
        return;
    }

    ProElement sketcher_elem = NULL;
    ProSection section = NULL;
    int allocated_section = 0;
    st = elem_get_by_path3(ext_tree, PRO_E_SWEEP_PROF_COMP, PRO_E_SWEEP_SECTION, PRO_E_SKETCHER, &sketcher_elem);
    if (st == PRO_TK_NO_ERROR && sketcher_elem) {
        ProAppData ptr = NULL;
        if (ProElementSpecialvalueGet(sketcher_elem, NULL, &ptr) == PRO_TK_NO_ERROR && ptr) {
            section = (ProSection)ptr;
        }
    }
    if (!section) {
        st = ProSection2DAlloc(&section);
        if (st == PRO_TK_NO_ERROR) {
            allocated_section = 1;
            if (!sketcher_elem) {
                ProElement prof_e = NULL, sec_e = NULL;
                st = elem_get_or_add_compound(ext_tree, PRO_E_SWEEP_PROF_COMP, &prof_e);
                if (st == PRO_TK_NO_ERROR) st = elem_get_or_add_compound(prof_e, PRO_E_SWEEP_SECTION, &sec_e);
                if (st == PRO_TK_NO_ERROR) {
                    st = ProElementAlloc(PRO_E_SKETCHER, &sketcher_elem);
                    if (st == PRO_TK_NO_ERROR) st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
                    if (st == PRO_TK_NO_ERROR) st = ProElemtreeElementAdd(sec_e, NULL, sketcher_elem);
                }
            } else {
                st = ProElementSpecialvalueSet(sketcher_elem, (ProAppData)section);
            }
        }
    }

    if (st == PRO_TK_NO_ERROR && section) {
        st = add_entities_to_section(section, &sec_spec);
    }

    ProSectionShape solved_shape = PRO_SECSHAPE_EMPTY;
    if (st == PRO_TK_NO_ERROR) {
        const double origin_csys[2] = {0.0, 0.0};
        st = solve_and_validate_closed_section(section, 0, origin_csys, &solved_shape, sec_diag, sizeof(sec_diag));
    }

    ProMatrix loc_mat;
    int has_loc = 0;
    if (st == PRO_TK_NO_ERROR && section && ProSectionLocationGet(section, loc_mat) == PRO_TK_NO_ERROR) {
        has_loc = 1;
    }

    if (st == PRO_TK_NO_ERROR && is_cut) {
        st = elem_set_or_add_int(ext_tree, PRO_E_STD_MATRLSIDE, PRO_SWEEP_MATERIAL_SIDE_TWO);
    }
    if (st == PRO_TK_NO_ERROR) {
        ProElement body_elem = NULL;
        st = elem_get_or_add_compound(ext_tree, PRO_E_BODY, &body_elem);
        if (st == PRO_TK_NO_ERROR) {
            elem_remove_if_present(body_elem, PRO_E_BODY_SELECT);
            if (is_cut) {
                if (has_body_id) {
                    ProModelitem bitem;
                    st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
                    if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
                } else {
                    st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_ALL);
                }
            } else if (new_body) {
                st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
            } else if (has_body_id) {
                ProModelitem bitem;
                st = ProModelitemInit((ProMdl)solid, body_id, PRO_BODY, &bitem);
                if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
            } else {
                ProSolidBody def_body;
                if (ProSolidDefaultBodyGet(solid, &def_body) == PRO_TK_NO_ERROR) {
                    ProModelitem bitem;
                    st = ProModelitemInit((ProMdl)solid, def_body.id, PRO_BODY, &bitem);
                    if (st == PRO_TK_NO_ERROR) st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_SELECTED);
                    if (st == PRO_TK_NO_ERROR) st = elem_add_item_ref(body_elem, PRO_E_BODY_SELECT, &bitem);
                } else {
                    st = elem_set_or_add_int(body_elem, PRO_E_BODY_USE, PRO_BODY_USE_NEW);
                }
            }
        }
    }

    memset(&errors, 0, sizeof(errors));
    if (st == PRO_TK_NO_ERROR) {
        st = redefine_feature_with_opts(&sweep_feat, ext_tree, PRO_FEAT_CR_NO_OPTS, &errors);
    }

    if (allocated_section && section) ProSectionFree(&section);
    ProFeatureElemtreeFree(&sweep_feat, ext_tree);

    if (st != PRO_TK_NO_ERROR) {
        delete_feature_silent(solid, sweep_feat.id);
        delete_feature_silent(solid, crv_feat.id);
        emit_error_ex("helical_sweep_create", st, 0,
                      sec_diag[0] ? sec_diag : "Failed to complete helical sweep feature.",
                      &errors, sweep_feat.id, NULL, 0);
        return;
    }

    write_receipt_t receipt;
    if (!verify_write_receipt(solid, &sweep_feat, len_to_mm, vol_before, !is_cut, &receipt))
        return;

    char model_name[PRO_MDLNAME_SIZE * 4] = {0};
    model_full_name_utf8((ProMdl)solid, mtype, model_name, sizeof(model_name));

    jbuf_t out;
    jb_init(&out);
    jb_char(&out, '{');
    int first = 1;
    jb_key(&out, "ok", &first); jb_bool(&out, 1);
    append_receipt_fields(&out, &first, model_name, &receipt);
    jb_key(&out, "mode", &first); jb_str(&out, mode_str);
    jb_key(&out, "trajectory_feature_id", &first); jb_int(&out, crv_feat.id);
    jb_key(&out, "trajectory_curve_id", &first); jb_int(&out, curve_item.id);
    jb_key(&out, "radius_mm", &first); jb_double(&out, radius_mm);
    jb_key(&out, "end_radius_mm", &first); jb_double(&out, end_radius_mm);
    jb_key(&out, "pitch_mm", &first); jb_double(&out, pitch_mm);
    jb_key(&out, "length_mm", &first); jb_double(&out, length_mm);
    jb_key(&out, "turns", &first); jb_double(&out, length_mm / pitch_mm);
    jb_key(&out, "right_handed", &first); jb_bool(&out, right_handed);
    double axis_origin_mm[3] = { axis_origin[0] * len_to_mm, axis_origin[1] * len_to_mm, axis_origin[2] * len_to_mm };
    jb_key(&out, "axis_origin_mm", &first); jb_vec3(&out, axis_origin_mm);
    jb_key(&out, "axis_direction", &first); jb_vec3(&out, axis_w);
    jb_key(&out, "section_orientation", &first); jb_str(&out, orient_str);
    jb_key(&out, "parametric", &first); jb_bool(&out, parametric);
    if (parametric) {
        jb_key(&out, "parameters", &first);
        jb_char(&out, '{');
        int pf = 1;
        jb_key(&out, "pitch_param", &pf); jb_str(&out, pitch_param_a);
        jb_key(&out, "length_param", &pf); jb_str(&out, len_param_a);
        jb_key(&out, "radius_param", &pf); jb_str(&out, r0_param_a);
        if (is_tapered) {
            jb_key(&out, "end_radius_param", &pf); jb_str(&out, r1_param_a);
        }
        if (has_z0) {
            jb_key(&out, "z_start_param", &pf); jb_str(&out, z0_param_a);
        }
        jb_char(&out, '}');
    }
    if (has_loc) {
        double orig_mm[3] = { loc_mat[3][0] * len_to_mm, loc_mat[3][1] * len_to_mm, loc_mat[3][2] * len_to_mm };
        double sx[3] = { loc_mat[0][0], loc_mat[0][1], loc_mat[0][2] };
        double sy[3] = { loc_mat[1][0], loc_mat[1][1], loc_mat[1][2] };
        double sz[3] = { loc_mat[2][0], loc_mat[2][1], loc_mat[2][2] };
        jb_key(&out, "section_frame", &first);
        jb_char(&out, '{');
        int sf = 1;
        jb_key(&out, "origin_mm", &sf); jb_vec3(&out, orig_mm);
        jb_key(&out, "x_axis", &sf); jb_vec3(&out, sx);
        jb_key(&out, "y_axis", &sf); jb_vec3(&out, sy);
        jb_key(&out, "normal", &sf); jb_vec3(&out, sz);
        jb_char(&out, '}');
    }
    jb_char(&out, '}');
    emit_json_line(&out);
    jb_free(&out);
}

/* ========================================================================= */
/*                           JSON Dispatcher                                 */
/* ========================================================================= */

void run_modeling_json(void)
{
    size_t len = 0;
    char *raw = read_stdin_utf8(MAX_STDIN_JSON_BYTES, &len);
    if (!raw || len == 0) {
        free(raw);
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Empty or unreadable UTF-8 JSON request on stdin.");
        return;
    }
    jval_t *req = jval_parse(raw, len);
    free(raw);
    if (!req || req->type != J_OBJECT) {
        jval_free(req);
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Malformed JSON object on stdin.");
        return;
    }

    const char *op = NULL;
    if (!jobj_get_string(req, "op", &op)) {
        jval_free(req);
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Missing required 'op' string in JSON request.");
        return;
    }

    if (strcmp(op, "inspect_references") == 0) {
        op_inspect_references(req);
    } else if (strcmp(op, "datum_plane_offset") == 0) {
        op_datum_plane_offset(req);
    } else if (strcmp(op, "extrude_feature") == 0) {
        op_extrude_feature(req);
    } else if (strcmp(op, "pattern_feature") == 0) {
        op_pattern_feature(req);
    } else if (strcmp(op, "edge_round") == 0) {
        op_edge_round(req);
    } else if (strcmp(op, "edge_chamfer") == 0) {
        op_edge_chamfer(req);
    } else if (strcmp(op, "revolve_feature") == 0) {
        op_revolve_feature(req);
    } else if (strcmp(op, "helical_sweep_feature") == 0) {
        op_helical_sweep_feature(req);
    } else if (strcmp(op, "hole_feature") == 0) {
        op_hole_feature(req);
    } else if (strcmp(op, "assembly_cutout") == 0) {
        op_assembly_cutout(req);
    } else if (strcmp(op, "part_create") == 0) {
        op_part_create(req);
    } else if (strcmp(op, "assembly_create") == 0) {
        op_assembly_create(req);
    } else if (strcmp(op, "part_save") == 0) {
        op_part_save(req);
    } else {
        emit_error("input", PRO_TK_BAD_INPUTS, 0, "Unknown modeling operation.");
    }

    jval_free(req);
}
