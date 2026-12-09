# RdbStore 与 DAO 完整模式

> 本文件覆盖 HarmonyOS 关系型数据库（relationalStore）的完整使用模式，从初始化到 CRUD，替代 Android Room 的全部功能。

---

## RdbStore 打开、迁移与发布

按生产数据库文件、Context 作用域和访问路径确定唯一 Store owner。先确认是复用现有 DAO、
兼容既有表，还是新建仓储。同一个 owner 的并发调用必须等待同一个 opening；持有过渡句柄
期间，DAO 只能等待初始化完成。失败后清理该 owner 持有的过渡句柄，并允许下一次重试。

下面的合成例给旧表增加 `title`，已有值保留。示例中空标题可用文件名回填，项目需根据
实际数据语义确认回填、冲突和唯一键策略。版本 2 可以从新库、旧库或补列后中断的旧库恢复。

```typescript
import { relationalStore } from '@kit.ArkData'

export class AppDatabase {
  private static instance: AppDatabase | null = null
  private rdbStore: relationalStore.RdbStore | null = null
  private opening: Promise<void> | null = null

  private constructor() {}

  static getInstance(): AppDatabase {
    if (!AppDatabase.instance) {
      AppDatabase.instance = new AppDatabase()
    }
    return AppDatabase.instance
  }

  init(context: Context): Promise<void> {
    if (this.rdbStore !== null) return Promise.resolve()
    if (this.opening === null) {
      this.opening = this.openAndPrepare(context).finally(() => { this.opening = null })
    }
    return this.opening
  }

  private async openAndPrepare(context: Context): Promise<void> {
    const store = await relationalStore.getRdbStore(context, {
      name: 'app.db',
      securityLevel: relationalStore.SecurityLevel.S1  // S1=低安全，S2=中，S3=高，S4=极高
    })
    try {
      if (store.version > 2) throw new Error('The store version is newer than this schema')
      await store.executeSql(
        "CREATE TABLE IF NOT EXISTS media (id TEXT PRIMARY KEY, filename TEXT NOT NULL, title TEXT NOT NULL DEFAULT '')"
      )
      const columns = await store.querySql('PRAGMA table_info(media)')
      let hasTitle = false
      try {
        const name = columns.getColumnIndex('name')
        while (columns.goToNextRow()) {
          hasTitle = hasTitle || columns.getString(name) === 'title'
        }
      } finally {
        columns.close()
      }
      if (!hasTitle) {
        await store.executeSql("ALTER TABLE media ADD COLUMN title TEXT NOT NULL DEFAULT ''")
      }

      if (store.version < 2) {
        store.beginTransaction()
        try {
          await store.executeSql("UPDATE media SET title = filename WHERE title = ''")
          store.commit()
        } catch (failure) {
          try {
            store.rollBack()
          } catch {
            // Record rollback diagnostics and let the owner discard this handle.
          }
          throw failure
        }
      }
      await store.executeSql('CREATE INDEX IF NOT EXISTS idx_media_title ON media(title)')
      if (store.version < 2) store.version = 2
      this.rdbStore = store
    } catch (failure) {
      try {
        await store.close()
      } catch {
        // Report cleanup failures through the owner diagnostics in production.
      }
      throw failure
    }
  }

  getStore(): relationalStore.RdbStore {
    if (!this.rdbStore) throw new Error('Database not initialized. Call init() first.')
    return this.rdbStore
  }
}
```

### 迁移步序和验证

1. **结构**。在目标 SDK 与实际表结构上读取命中条件。使用当前可见结构逐表、逐列探测，关闭
   ResultSet，再做可重复的 DDL。把 DDL 写入和依赖该结构的探测分开，保留提交边界。
2. **数据**。在结构可用后启动数据事务，按已确认的编码、空值、关系、删除和冲突规则回填。
   失败回滚；数据事务成功后继续下一阶段，任一步中断重启均可重新核对和执行。
3. **约束及索引**。确认列和关联数据到位，再按实际查询及约束创建索引或作一致性核对。
4. **发布**。最后写目标版本，再发布 ready。业务读写只使用 ready 句柄。版本值标识阶段完成，
   迁移验证仍需核对实际 schema 与数据。

验证夹具使用与生产一致的 Context 作用域、数据库路径和权限。记录首装、旧版本及已补部分
结构的旧库覆盖。主机 SQL 样例证明语句或分支逻辑，静态门禁提示风险，原生设备证据另作绑定。

**SecurityLevel 选择指南**：

| 级别 | 适用数据 | 示例 |
|------|---------|------|
| S1 | 公开数据 | 新闻缓存、配置 |
| S2 | 内部数据 | 用户偏好、搜索历史 |
| S3 | 敏感数据 | 聊天记录、个人信息 |
| S4 | 关键数据 | 密钥、认证凭据 |

---

## 建表 SQL 模板

```typescript
// 完整建表（含 NOT NULL、DEFAULT、自增主键）
const CREATE_MEDIA_TABLE = `CREATE TABLE IF NOT EXISTS media (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  filename TEXT NOT NULL,
  full_path TEXT NOT NULL,
  parent_path TEXT NOT NULL,
  last_modified INTEGER NOT NULL DEFAULT 0,
  date_taken INTEGER NOT NULL DEFAULT 0,
  size INTEGER NOT NULL DEFAULT 0,
  type INTEGER NOT NULL DEFAULT 0,
  video_duration INTEGER NOT NULL DEFAULT 0,
  is_favorite INTEGER NOT NULL DEFAULT 0,
  deleted_ts INTEGER NOT NULL DEFAULT 0,
  media_store_id INTEGER NOT NULL DEFAULT 0
)`

// 唯一索引（替代 Room @Entity(indices)）
const CREATE_MEDIA_INDEX =
  'CREATE UNIQUE INDEX IF NOT EXISTS idx_media_full_path ON media(full_path)'

// 普通索引（加速查询）
const CREATE_PARENT_INDEX =
  'CREATE INDEX IF NOT EXISTS idx_media_parent ON media(parent_path)'
```

**从 Room @Entity 转换规则**：

| Room 注解 | SQL 写法 |
|----------|---------|
| `@PrimaryKey(autoGenerate = true)` | `INTEGER PRIMARY KEY AUTOINCREMENT` |
| `@ColumnInfo(name = "xxx")` | 直接用字段名 |
| `@Entity(indices = [@Index(value = ["path"], unique = true)])` | `CREATE UNIQUE INDEX ...` |
| `@TypeConverter` | 手动在 DAO 中转换 |

---

## ResultSet 解析

**标准解析模式**：

```typescript
private parseResultSet(rs: relationalStore.ResultSet): Medium {
  const medium = new Medium()
  medium.id = rs.getLong(rs.getColumnIndex('id'))
  medium.filename = rs.getString(rs.getColumnIndex('filename'))
  medium.fullPath = rs.getString(rs.getColumnIndex('full_path'))
  medium.parentPath = rs.getString(rs.getColumnIndex('parent_path'))
  medium.lastModified = rs.getLong(rs.getColumnIndex('last_modified'))
  medium.dateTaken = rs.getLong(rs.getColumnIndex('date_taken'))
  medium.size = rs.getLong(rs.getColumnIndex('size'))
  medium.type = rs.getLong(rs.getColumnIndex('type'))
  medium.videoDuration = rs.getLong(rs.getColumnIndex('video_duration'))
  medium.isFavorite = rs.getLong(rs.getColumnIndex('is_favorite')) !== 0
  medium.deletedTs = rs.getLong(rs.getColumnIndex('deleted_ts'))
  return medium
}
```

**遍历 ResultSet**：

```typescript
async queryAll(): Promise<Medium[]> {
  const store = this.getStore()
  const resultSet = await store.querySql('SELECT * FROM media WHERE deleted_ts = 0')
  const results: Medium[] = []
  while (resultSet.goToNextRow()) {
    results.push(this.parseResultSet(resultSet))
  }
  resultSet.close()  // 必须关闭！否则资源泄漏
  return results
}
```

**关键规则**：
- ✅ `resultSet.close()` 必须在每个查询方法中调用
- ✅ 使用 `goToNextRow()` 遍历（不是 `goToFirstRow` + `goToNextRow` 组合）
- ✅ `getColumnIndex()` 获取列索引，不要硬编码数字
- ❌ 不要在 try 块外使用 resultSet（可能已关闭）

---

## DAO 标准 CRUD 方法

```typescript
export class MediumDao {
  private getStore(): relationalStore.RdbStore {
    return AppDatabase.getInstance().getStore()
  }

  // === 查询 ===
  async getByPath(path: string): Promise<Medium[]> {
    const store = this.getStore()
    const resultSet = await store.querySql(
      'SELECT * FROM media WHERE deleted_ts = 0 AND parent_path = ? ORDER BY last_modified DESC',
      [path]
    )
    const results: Medium[] = []
    while (resultSet.goToNextRow()) {
      results.push(this.parseResultSet(resultSet))
    }
    resultSet.close()
    return results
  }

  async getById(id: number): Promise<Medium | null> {
    const store = this.getStore()
    const resultSet = await store.querySql(
      'SELECT * FROM media WHERE id = ?', [id]
    )
    let result: Medium | null = null
    if (resultSet.goToNextRow()) {
      result = this.parseResultSet(resultSet)
    }
    resultSet.close()
    return result
  }

  // === 插入 ===
  async insert(medium: Medium): Promise<number> {
    const store = this.getStore()
    const bucket: relationalStore.ValuesBucket = {
      'filename': medium.filename,
      'full_path': medium.fullPath,
      'parent_path': medium.parentPath,
      'last_modified': medium.lastModified,
      'date_taken': medium.dateTaken,
      'size': medium.size,
      'type': medium.type,
      'video_duration': medium.videoDuration,
      'is_favorite': medium.isFavorite ? 1 : 0,
      'deleted_ts': medium.deletedTs,
    }
    return await store.insert('media', bucket)
  }

  // === 更新 ===
  async updateFavorite(id: number, isFavorite: boolean): Promise<number> {
    const store = this.getStore()
    const bucket: relationalStore.ValuesBucket = {
      'is_favorite': isFavorite ? 1 : 0
    }
    const predicates = new relationalStore.RdbPredicates('media')
    predicates.equalTo('id', id)
    return await store.update(bucket, predicates)
  }

  // === 删除（软删除）===
  async softDelete(id: number): Promise<number> {
    const store = this.getStore()
    const bucket: relationalStore.ValuesBucket = {
      'deleted_ts': Date.now()
    }
    const predicates = new relationalStore.RdbPredicates('media')
    predicates.equalTo('id', id)
    return await store.update(bucket, predicates)
  }

  // === 删除（硬删除）===
  async hardDelete(id: number): Promise<number> {
    const store = this.getStore()
    const predicates = new relationalStore.RdbPredicates('media')
    predicates.equalTo('id', id)
    return await store.delete(predicates)
  }

  // === 批量插入/更新 ===
  async upsertBatch(items: Medium[]): Promise<void> {
    const store = this.getStore()
    for (const item of items) {
      await store.executeSql(
        `INSERT OR REPLACE INTO media
        (filename, full_path, parent_path, last_modified, date_taken, size, type, video_duration, is_favorite, deleted_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        [item.filename, item.fullPath, item.parentPath, item.lastModified,
         item.dateTaken, item.size, item.type, item.videoDuration,
         item.isFavorite ? 1 : 0, item.deletedTs]
      )
    }
  }

  private parseResultSet(rs: relationalStore.ResultSet): Medium {
    const medium = new Medium()
    medium.id = rs.getLong(rs.getColumnIndex('id'))
    medium.filename = rs.getString(rs.getColumnIndex('filename'))
    medium.fullPath = rs.getString(rs.getColumnIndex('full_path'))
    medium.parentPath = rs.getString(rs.getColumnIndex('parent_path'))
    medium.lastModified = rs.getLong(rs.getColumnIndex('last_modified'))
    medium.dateTaken = rs.getLong(rs.getColumnIndex('date_taken'))
    medium.size = rs.getLong(rs.getColumnIndex('size'))
    medium.type = rs.getLong(rs.getColumnIndex('type'))
    medium.videoDuration = rs.getLong(rs.getColumnIndex('video_duration'))
    medium.isFavorite = rs.getLong(rs.getColumnIndex('is_favorite')) !== 0
    medium.deletedTs = rs.getLong(rs.getColumnIndex('deleted_ts'))
    return medium
  }
}
```

---

## INSERT OR REPLACE vs ON CONFLICT DO UPDATE

**关键区别**：

| 方式 | 行为 | id 变化 | 适用场景 |
|------|------|--------|---------|
| `INSERT OR REPLACE` | 先删旧行再插新行 | ✅ 会变（新自增值） | id 不重要的缓存数据 |
| `INSERT ... ON CONFLICT DO UPDATE` | 原地更新 | ❌ 不变 | id 作为外键引用时 |

```typescript
// INSERT OR REPLACE — id 会变化！
await store.executeSql(
  'INSERT OR REPLACE INTO media (full_path, filename, last_modified) VALUES (?, ?, ?)',
  [path, name, modified]
)

// ON CONFLICT DO UPDATE — id 不变（推荐）
await store.executeSql(
  `INSERT INTO media (full_path, filename, last_modified)
   VALUES (?, ?, ?)
   ON CONFLICT(full_path) DO UPDATE SET
   filename = excluded.filename,
   last_modified = excluded.last_modified`,
  [path, name, modified]
)
```

**选择指南**：
- 缓存数据（如媒体列表）→ `INSERT OR REPLACE` 简单直接
- 需要 id 稳定（如外键关联、收藏记录）→ `ON CONFLICT DO UPDATE`
- 不确定时 → 用 `ON CONFLICT DO UPDATE` 更安全

---

## Preferences 值类型限制

Preferences 只支持以下值类型：

| 类型 | 示例 |
|------|------|
| `number` | `42`, `3.14` |
| `string` | `'hello'` |
| `boolean` | `true`, `false` |
| `number[]` | `[1, 2, 3]` |
| `string[]` | `['a', 'b']` |
| `boolean[]` | `[true, false]` |

**不支持**：对象、Set、Map、嵌套数组

**存储复杂类型的解决方案**：

```typescript
// Set<string> → JSON 序列化
get pinnedFolders(): Set<string> {
  const json = this.getString(PINNED_FOLDERS, '[]')
  try {
    return new Set(JSON.parse(json) as string[])
  } catch {
    return new Set()
  }
}

async setPinnedFolders(v: Set<string>): Promise<void> {
  await this.putString(PINNED_FOLDERS, JSON.stringify(Array.from(v)))
}

// 对象 → JSON 序列化
async saveUserProfile(profile: UserProfile): Promise<void> {
  await this.putString('user_profile', JSON.stringify(profile))
}
```
