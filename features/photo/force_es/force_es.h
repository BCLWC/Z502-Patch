#ifndef Z502_FEAT_FORCE_ES_H
#define Z502_FEAT_FORCE_ES_H

/* 强制电子快门开关：默认关闭，状态保存在 Word4。 */
unsigned int z502_force_es_menu_get(void);
void         z502_force_es_menu_pick(unsigned int idx);
void         z502_force_es_tick(void);
unsigned int z502_force_es_is_enabled(void);

#endif /* Z502_FEAT_FORCE_ES_H */
