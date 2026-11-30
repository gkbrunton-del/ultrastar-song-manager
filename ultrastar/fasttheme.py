"""Quicker drawing for the Sun Valley (sv-ttk) theme, pixel for pixel the same.

A ttk image element stretches by *tiling*: the middle of its picture is
copied again and again across the widget, one small Tk image draw per tile
(ttkImage.c, Ttk_Fill).  sv-ttk's pictures are tiny (a 40x40 notebook border,
20x20 buttons) and have see-through corners, and on Windows every draw of
such a picture is a slow alpha blend.  A full notebook page therefore costs
thousands of draws: switching tabs took 0.4-0.7 s.

speed_up(root) gives every stretchable sv-ttk element a twin whose picture
is the same, already tiled out to ~256 px (corners and edges kept as they
are), and points the widget layouts at the twins.  ttk then needs a handful
of draws where it needed thousands; what lands on screen is identical,
because the bigger middle is the original middle repeated from the same
origin.  The twins keep the original picture's size as their minimum size,
so no widget grows.  Anything unexpected (another sv-ttk version...) leaves
the theme as it is.
"""
import os
import re

TARGET = 256          # tile the stretched middle out to at least this many pixels

# Tcl: build the twins and re-point the layouts of one theme
_TCL = r"""
namespace eval ::usfast {}

proc ::usfast::bigger {img bl bt br bb sx sy} {
    # img with its middle tiled out: corners stay, edges and middle repeat
    # from the same origin as ttk's own tiling, so the drawn result is equal
    set w [image width $img]; set h [image height $img]
    set cw [expr {$w - $bl - $br}]; set ch [expr {$h - $bt - $bb}]
    set nw $cw; set nh $ch
    if {$sx && $cw > 0} { set nw [expr {$cw * int(ceil(double($::usfast::target) / $cw))}] }
    if {$sy && $ch > 0} { set nh [expr {$ch * int(ceil(double($::usfast::target) / $ch))}] }
    if {$nw == $cw && $nh == $ch} { return $img }
    set W [expr {$bl + $nw + $br}]; set H [expr {$bt + $nh + $bb}]
    set n [image create photo -width $W -height $H]
    set xs [list [list 0 $bl 0 $bl] [list $bl [expr {$w - $br}] $bl [expr {$W - $br}]] \
                [list [expr {$w - $br}] $w [expr {$W - $br}] $W]]
    set ys [list [list 0 $bt 0 $bt] [list $bt [expr {$h - $bb}] $bt [expr {$H - $bb}]] \
                [list [expr {$h - $bb}] $h [expr {$H - $bb}] $H]]
    foreach xr $xs {
        lassign $xr fx0 fx1 tx0 tx1
        if {$fx1 <= $fx0} continue
        foreach yr $ys {
            lassign $yr fy0 fy1 ty0 ty1
            if {$fy1 <= $fy0} continue
            $n copy $img -from $fx0 $fy0 $fx1 $fy1 -to $tx0 $ty0 $tx1 $ty1
        }
    }
    return $n
}

proc ::usfast::border {spec} {
    # ttk -border: 1, 2 or 4 numbers -> left top right bottom
    switch [llength $spec] {
        0 { return {0 0 0 0} }
        1 { return [list $spec $spec $spec $spec] }
        2 { lassign $spec a b; return [list $a $b $a $b] }
        3 { lassign $spec a b c; return [list $a $b $c $b] }
        default { return [lrange $spec 0 3] }
    }
}

proc ::usfast::twin {theme name args} {
    # args: the element's image spec and options as sv-ttk created it
    set spec [lindex $args 0]
    set opts [lrange $args 1 end]
    if {[dict exists $opts -sticky]} { set sticky [dict get $opts -sticky] } else { set sticky nsew }
    set sx [expr {[string first e $sticky] >= 0 && [string first w $sticky] >= 0}]
    set sy [expr {[string first n $sticky] >= 0 && [string first s $sticky] >= 0}]
    if {!$sx && !$sy} { return "" }
    if {[dict exists $opts -border]} { set b [dict get $opts -border] } else { set b 0 }
    lassign [::usfast::border $b] bl bt br bb
    set base [lindex $spec 0]
    set newspec {}
    set i 0
    foreach item $spec {
        # images at even positions after the first: {state img state img ...}
        if {$i == 0 || $i % 2 == 0} {
            set key "$item,$bl,$bt,$br,$bb,$sx,$sy"
            if {![info exists ::usfast::made($key)]} {
                set ::usfast::made($key) [::usfast::bigger $item $bl $bt $br $bb $sx $sy]
            }
            lappend newspec $::usfast::made($key)
        } else {
            lappend newspec $item
        }
        incr i
    }
    if {$newspec eq $spec} { return "" }
    if {![dict exists $opts -width]} { dict set opts -width [image width $base] }
    if {![dict exists $opts -height]} { dict set opts -height [image height $base] }
    set fast "Usfast$name"
    ttk::style theme settings $theme {
        ttk::style element create $fast image $newspec {*}$opts
    }
    return $fast
}
"""

# the widget styles whose layouts may use sv-ttk image elements
STYLES = ("TButton", "Accent.TButton", "Toolbutton", "TMenubutton", "TCheckbutton",
          "Switch.TCheckbutton", "Toggle.TButton", "TRadiobutton", "TEntry",
          "TCombobox", "TSpinbox", "Horizontal.TProgressbar", "Vertical.TProgressbar",
          "Horizontal.TScale", "Vertical.TScale", "Horizontal.TScrollbar",
          "Vertical.TScrollbar", "TSeparator", "Horizontal.TSeparator",
          "Vertical.TSeparator", "TSizegrip", "Card.TFrame", "TLabelframe",
          "TNotebook", "TNotebook.Tab", "Treeview", "Heading", "Item", "Cell", "Row",
          "OptionMenu.TMenubutton", "TPanedwindow")

_CREATE = re.compile(r"^\s*ttk::style element create (\S+) image (.+)$", re.S)


def _elements(tk, path):
    """-> (namespace, [(element name, rest of the create command)]) from an
    sv-ttk theme file (a command may go on over several lines)."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().replace("\\\n", " ").splitlines()
    ns = next((m.group(1) for m in (re.search(r"namespace eval (\S+) \{", ln)
                                    for ln in lines) if m), "")
    out, i = [], 0
    while i < len(lines):
        if "ttk::style element create" in lines[i] and " image " in lines[i]:
            cmd = lines[i]
            while tk.call("info", "complete", cmd) in (0, "0") and i + 1 < len(lines):
                i += 1
                cmd += " " + lines[i]
            m = _CREATE.match(cmd)
            if m:
                out.append((m.group(1), m.group(2)))
        i += 1
    return ns, out


def speed_up(root):
    """Give the loaded sv-ttk themes their quick twins (once per Tk root).
    -> number of elements sped up (0 when sv-ttk isn't loaded or anything
    looks different from what this expects)."""
    tk = root.tk
    try:
        if tk.eval("info exists ::usfast::done") == "1":
            return int(tk.eval("set ::usfast::done"))
        import sv_ttk
        folder = os.path.join(os.path.dirname(sv_ttk.__file__), "theme")
        themes = set(tk.splitlist(tk.call("ttk::style", "theme", "names")))
    except Exception:
        return 0
    tk.eval(_TCL)
    tk.eval(f"set ::usfast::target {TARGET}")
    total = 0
    for fname, theme in (("dark.tcl", "sun-valley-dark"), ("light.tcl", "sun-valley-light")):
        if theme not in themes:
            continue
        try:
            total += _speed_up_theme(tk, theme, os.path.join(folder, fname))
        except Exception:                # leave the rest of the theme as it is
            continue
    tk.eval(f"set ::usfast::done {total}")
    return total


def _speed_up_theme(tk, theme, path):
    ns, found = _elements(tk, path)
    if not ns:
        return 0
    names = {}
    for name, rest in found:
        # evaluate the element's arguments where sv-ttk's image array lives
        args = tk.eval(f"namespace eval {ns} {{list {rest}}}")
        fast = tk.call("::usfast::twin", theme, name, *tk.splitlist(args))
        if fast:
            names[name] = str(fast)
    if not names:
        return 0
    pat = re.compile(r"(?<![\w.])(" + "|".join(re.escape(n) for n in
                                              sorted(names, key=len, reverse=True))
                     + r")(?![\w.])")
    for style in STYLES:
        try:
            layout = tk.eval(f"ttk::style theme settings {theme} "
                             f"{{ttk::style layout {style}}}")
        except Exception:                # no such layout in this theme
            continue
        new = pat.sub(lambda m: names[m.group(1)], str(layout))
        if new != str(layout):
            tk.call("ttk::style", "theme", "settings", theme,
                    f"ttk::style layout {style} {{{new}}}")
    return len(names)
