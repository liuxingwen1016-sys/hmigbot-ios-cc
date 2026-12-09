//
//  I2HBundleHashCore.m
//
//  Foundation-only bundle hashing core matching ios_evidence_protocol.py source_identity().
//

#import "I2HBundleHashCore.h"
#import <CommonCrypto/CommonDigest.h>
#include <stdlib.h>
#include <limits.h>
#include <errno.h>
#include <string.h>

static NSComparisonResult CompareUTF8(NSString *first, NSString *second) {
    NSData *left = [first dataUsingEncoding:NSUTF8StringEncoding];
    NSData *right = [second dataUsingEncoding:NSUTF8StringEncoding];
    int comparison = memcmp(left.bytes, right.bytes, MIN(left.length, right.length));
    if (comparison != 0) {
        return comparison < 0 ? NSOrderedAscending : NSOrderedDescending;
    }
    if (left.length == right.length) {
        return NSOrderedSame;
    }
    return left.length < right.length ? NSOrderedAscending : NSOrderedDescending;
}

@implementation I2HBundleHashResult

+ (instancetype)successWithHash:(NSString *)sha256Hex {
    I2HBundleHashResult *result = [[I2HBundleHashResult alloc] init];
    result->_success = YES;
    result->_sha256Hex = [sha256Hex copy];
    result->_error = nil;
    return result;
}

+ (instancetype)failureWithError:(NSError *)error {
    I2HBundleHashResult *result = [[I2HBundleHashResult alloc] init];
    result->_success = NO;
    result->_sha256Hex = nil;
    result->_error = error;
    return result;
}

@end

@implementation I2HBundleHashCore

+ (I2HBundleHashResult *)computeHashAtURL:(NSURL *)bundleURL {
    NSFileManager *fileManager = [NSFileManager defaultManager];

    // Get the input path
    NSString *inputPath = [bundleURL path];

    // Use realpath() to fully canonicalize the bundle path
    // This handles both /var -> /private/var aliases AND symlinked bundle roots
    // realpath() normalizes Unicode to NFD, but we only use it for the bundle root
    // Child enumeration preserves raw filesystem bytes
    char resolvedBundleC[PATH_MAX];
    if (!inputPath.length || !realpath([inputPath UTF8String], resolvedBundleC)) {
        int cause = inputPath.length ? errno : EINVAL;
        NSError *error = [NSError errorWithDomain:NSPOSIXErrorDomain
                                            code:cause
                                        userInfo:@{NSLocalizedDescriptionKey: [NSString stringWithFormat:@"realpath failed: %s", strerror(cause)]}];
        return [I2HBundleHashResult failureWithError:error];
    }

    NSString *bundlePath = [NSString stringWithUTF8String:resolvedBundleC];
    BOOL isBundleDirectory = NO;
    if (!bundlePath || ![fileManager fileExistsAtPath:bundlePath isDirectory:&isBundleDirectory] || !isBundleDirectory) {
        NSError *error = [NSError errorWithDomain:@"I2HBundleHashCore"
                                            code:-1
                                            userInfo:@{NSLocalizedDescriptionKey: @"Bundle root must be a directory"}];
        return [I2HBundleHashResult failureWithError:error];
    }
    NSURL *resolvedBundleURL = [NSURL fileURLWithPath:bundlePath isDirectory:YES];
    NSString *bundlePrefix = [bundlePath hasSuffix:@"/"] ? bundlePath : [bundlePath stringByAppendingString:@"/"];

    // EXCLUDED_PARTS from ios_evidence_protocol.py
    NSSet<NSString *> *excludedParts = [NSSet setWithArray:@[@".git", @".build", @"DerivedData", @"build", @"dist", @"node_modules"]];

    // Collect all files recursively, excluding symlinks and excluded parts
    // Store both relative path (for hashing) and absolute path (for reading)
    NSMutableArray<NSDictionary *> *files = [NSMutableArray array];
    __block NSError *enumerationError = nil;

    NSDirectoryEnumerator *enumerator = [fileManager enumeratorAtURL:resolvedBundleURL
                                          includingPropertiesForKeys:@[NSURLIsSymbolicLinkKey, NSURLIsDirectoryKey, NSURLIsRegularFileKey]
                                                             options:0
                                                        errorHandler:^BOOL(NSURL *url, NSError *error) {
        // Enumeration error - fail closed
        enumerationError = error;
        return NO; // Stop enumeration
    }];
    if (enumerator == nil) {
        NSError *error = enumerationError ?: [NSError errorWithDomain:@"I2HBundleHashCore"
                                                                  code:-1
                                                              userInfo:@{NSLocalizedDescriptionKey: @"Unable to enumerate bundle root"}];
        return [I2HBundleHashResult failureWithError:error];
    }

    for (NSURL *fileURL in enumerator) {
        if (enumerationError != nil) {
            return [I2HBundleHashResult failureWithError:enumerationError];
        }

        NSNumber *isSymlink = nil;
        NSNumber *isDirectory = nil;
        NSNumber *isRegularFile = nil;
        NSError *resourceError = nil;

        // Check symlink first before following resource checks
        if (![fileURL getResourceValue:&isSymlink forKey:NSURLIsSymbolicLinkKey error:&resourceError]) {
            return [I2HBundleHashResult failureWithError:resourceError];
        }

        // Skip symlinks (Python: path.is_symlink())
        if ([isSymlink boolValue]) {
            continue;
        }

        if (![fileURL getResourceValue:&isDirectory forKey:NSURLIsDirectoryKey error:&resourceError]) {
            return [I2HBundleHashResult failureWithError:resourceError];
        }
        if ([isDirectory boolValue]) {
            if ([excludedParts containsObject:fileURL.lastPathComponent]) {
                [enumerator skipDescendants];
            }
            continue;
        }

        if (![fileURL getResourceValue:&isRegularFile forKey:NSURLIsRegularFileKey error:&resourceError]) {
            return [I2HBundleHashResult failureWithError:resourceError];
        }

        // Only hash regular files (Python: path.is_file() returns True only for regular files)
        // Skip directories, symlinks (already checked), FIFOs, sockets, and other non-regular files
        if (![isRegularFile boolValue]) {
            continue;
        }

        // Get relative path preserving exact Unicode bytes
        // Foundation URL path methods normalize Unicode, so use raw string operations
        // Get the raw path string directly from the file URL
        NSString *filePathRaw = [fileURL path];

        // Compute relative path by string prefix removal
        // Both filePathRaw and bundlePath may have /private/tmp vs /tmp aliases
        // but since we enumerate from resolvedURL, paths share the same resolved prefix
        NSString *relativePath = nil;
        if ([filePathRaw hasPrefix:bundlePrefix]) {
            relativePath = [filePathRaw substringFromIndex:bundlePrefix.length];
        } else {
            // Path doesn't start with bundle path - should not happen with proper enumeration
            // but handle defensively
            NSError *error = [NSError errorWithDomain:@"I2HBundleHashCore"
                                                code:-1
                                            userInfo:@{NSLocalizedDescriptionKey: [NSString stringWithFormat:@"File path outside bundle: %@", filePathRaw]}];
            return [I2HBundleHashResult failureWithError:error];
        }

        // Check if any path component is in excluded parts
        // Python: any(part in EXCLUDED_PARTS for part in path.relative_to(root).parts)
        NSArray<NSString *> *pathComponents = [relativePath pathComponents];
        BOOL shouldExclude = NO;
        for (NSString *component in pathComponents) {
            if ([excludedParts containsObject:component]) {
                shouldExclude = YES;
                break;
            }
        }

        if (!shouldExclude) {
            // Use filePathRaw as the absolute path for reading file content
            [files addObject:@{@"relative": relativePath, @"absolute": filePathRaw, @"components": pathComponents}];
        }
    }

    // Check for enumeration error after loop completion
    if (enumerationError != nil) {
        return [I2HBundleHashResult failureWithError:enumerationError];
    }

    // pathlib orders paths by components. Compare each component by Unicode code point.
    [files sortUsingComparator:^NSComparisonResult(NSDictionary *file1, NSDictionary *file2) {
        NSArray<NSString *> *left = file1[@"components"];
        NSArray<NSString *> *right = file2[@"components"];
        for (NSUInteger index = 0; index < MIN(left.count, right.count); index++) {
            NSComparisonResult order = CompareUTF8(left[index], right[index]);
            if (order != NSOrderedSame) {
                return order;
            }
        }
        if (left.count == right.count) {
            return NSOrderedSame;
        }
        return left.count < right.count ? NSOrderedAscending : NSOrderedDescending;
    }];

    // Compute hash: relative_posix_path + NUL + file_bytes + NUL
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);

    for (NSDictionary *file in files) {
        NSString *relativePath = file[@"relative"];
        NSString *absolutePath = file[@"absolute"];

        // Convert to POSIX path - Python: path.relative_to(root).as_posix()
        NSString *posixPath = relativePath;

        // Update hash with path (UTF-8 encoded) + NUL
        const char *pathBytes = [posixPath UTF8String];
        CC_SHA256_Update(&ctx, pathBytes, (CC_LONG)strlen(pathBytes));
        CC_SHA256_Update(&ctx, "\0", 1);

        // Read file bytes using stored absolute path
        NSError *readError = nil;
        NSData *fileData = [NSData dataWithContentsOfFile:absolutePath options:NSDataReadingMappedIfSafe error:&readError];

        if (readError != nil || fileData == nil) {
            NSError *error = readError ?: [NSError errorWithDomain:@"I2HBundleHashCore"
                                                              code:-1
                                                          userInfo:@{NSLocalizedDescriptionKey: [NSString stringWithFormat:@"Failed to read file: %@", relativePath]}];
            return [I2HBundleHashResult failureWithError:error];
        }

        // Update hash with file bytes + NUL
        const unsigned char *fileBytes = fileData.bytes;
        NSUInteger offset = 0;
        while (offset < fileData.length) {
            CC_LONG length = (CC_LONG)MIN(fileData.length - offset, (NSUInteger)(1024 * 1024));
            CC_SHA256_Update(&ctx, fileBytes + offset, length);
            offset += length;
        }
        CC_SHA256_Update(&ctx, "\0", 1);
    }

    // Finalize hash
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(digest, &ctx);

    // Convert to lowercase hex string (matching Python hexdigest())
    NSMutableString *hexString = [NSMutableString stringWithCapacity:CC_SHA256_DIGEST_LENGTH * 2];
    for (int i = 0; i < CC_SHA256_DIGEST_LENGTH; i++) {
        [hexString appendFormat:@"%02x", digest[i]];
    }

    return [I2HBundleHashResult successWithHash:hexString];
}

@end
